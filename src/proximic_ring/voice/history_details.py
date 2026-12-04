"""Plain-language, single-level history projection. Saved evidence stays intact."""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..text_processing.task_routing import EDIT_TASK_LABELS, LEGACY_EDIT_TASK_LABELS
from ..text_processing.model import ROUTED_EDIT_BODY_VARIANTS, ROUTED_EDIT_HYBRID, ROUTED_EDIT_VARIANT_LABELS, normalize_routed_edit_variant


def local_artifact(directory: Path, filename):
    if not isinstance(filename, str) or Path(filename).name != filename:
        return None
    path = directory / filename
    return path if not path.is_symlink() and path.is_file() else None


def _dict(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return value if isinstance(value, str) else ""


def _list(value):
    return value if isinstance(value, list) else []


def _duration(milliseconds):
    if not isinstance(milliseconds, (int, float)) or milliseconds < 0:
        return ""
    return f"{milliseconds / 1000:.2f} 秒"


def _step_duration(ms):
    if not isinstance(ms, (int, float)) or ms < 0:
        return ""
    if ms < .01:
        return "小于 0.01 毫秒"
    return f"{ms:.2f} 毫秒" if ms < 1000 else _duration(ms)


def edit_route_summary(request):
    if request.get("routed_edit_variant") != ROUTED_EDIT_HYBRID:
        return ""
    pipeline = request.get("edit_pipeline")
    if isinstance(pipeline, dict):
        return _text(pipeline.get("route"))
    # Earlier versions saved provider calls, but never timed their steps.
    names = {"select_location": "模型选择候选位置", "resolve_target": "模型定位原词",
             "confirm_edit": "模型确认候选改法", "review_edit": "模型复核初稿",
             "edit_result": "模型返回正文"}
    if request.get("status") == "completed" and request.get("edit_steps") == [] and not request.get("used_llm"):
        return "规则直接处理"
    return " → ".join(names.get(_dict(step).get("name"), "模型处理") for step in _list(request.get("edit_steps")))


def _edit_step_detail(step, call):
    """Render only the edit evidence, including each candidate's full replacement text."""
    data = _dict(step.get('model_input'))
    fields = []
    labels = {'old_word': '待改原词', 'phonetic_candidates': '读音候选', '备选': '候选位置与替换全文'}
    for key, value in data.items():
        if key == '备选':
            value = '\n\n'.join(f"{c['编号']}. {c['原词']}\n{c['仅替换后的全文']}" for c in _list(value)
                                if isinstance(c, dict) and {'编号', '原词', '仅替换后的全文'} <= c.keys())
        elif key == '各位置允许的写法':
            positions = []
            for i, slot in enumerate(_list(value), 1):
                number = _dict(slot).get('编号', i)
                words = _dict(slot).get('写法', slot)
                positions.append(f"T{number}  " + '、'.join(_text(w) for w in _list(words)))
            value = '\n'.join(positions)
        elif isinstance(value, list):
            value = '、'.join(_text(v) for v in value)
        if value or key in ('备选', '可能的原文片段（可全部舍弃）', '各位置允许的写法', '初稿', '候选初稿'):
            fields.append(f"{labels.get(key, key)}\n{value or '（空）'}")

    try:
        reply = _dict(json.loads(_text(call.get('output'))))
    except ValueError:
        reply = {}
    index = reply.get('index')
    if type(index) is int:
        fields.append('模型返回未选定位置' if index == 0 else f'模型返回候选编号 {index}')
    decisions = {'keep': '保留初稿' if call.get('name') == 'review_edit' else '保留原文',
                 'edit': '继续编辑初稿', 'translate': '翻译初稿', 'accept': '接受初稿',
                 'revise': '修订初稿', 'replace': '替换原词', 'whole': '按整段处理'}
    decision = decisions.get(_text(reply.get('decision')))
    if decision:
        fields.append('模型判断 · ' + decision)
    if reply.get('decision') == 'replace':
        change = _text(reply.get('old')) + ' → ' + _text(reply.get('new'))
        occurrence = reply.get('occurrence')
        if type(occurrence) is int:
            change += '（全部位置）' if occurrence == 0 else f'（第 {occurrence} 处）'
        fields.append(change)
    if reply.get('tail'):
        fields.append('剩余要求\n' + _text(reply['tail']))
    if isinstance(reply.get('modified_text'), str) and (reply['modified_text'] or not decision):
        fields.append('模型返回正文\n' + (reply['modified_text'] or '（空文本）'))
    return '\n\n'.join(fields)


def _hybrid_history(request):
    route = edit_route_summary(request)
    pipeline = request.get("edit_pipeline")
    calls = [_dict(call) for call in _list(request.get("edit_steps"))]
    if not isinstance(pipeline, dict):
        rows = [dict(label=f'模型请求 {i}', time='', detail=detail) for i, call in enumerate(calls, 1)
                if (detail := _edit_step_detail({}, call))]
        return route, rows, len(calls), "旧记录未保存分步耗时或输入候选" if route else ""

    rows = []
    count = 0
    for step in _list(pipeline.get("steps")):
        step = _dict(step)
        kind = step.get("kind")
        detail = ''
        if kind == "model":
            call = calls[count] if count < len(calls) else {}
            detail = _edit_step_detail(step, call)
            count += 1
        actor = {"rule": "规则", "model": "模型", "context": "上下文"}.get(kind, "")
        status = {"failed": "失败", "cancelled": "已中止"}.get(step.get("status"), "")
        rows.append({"label": " · ".join(filter(None, (actor, _text(step.get("label"))))),
                     "time": " · ".join(filter(None, (_step_duration(step.get("duration_ms")), status))),
                     "detail": detail})
    missing_inputs = any(_dict(step).get('kind') == 'model' and 'model_input' not in step
                         for step in _list(pipeline.get('steps')))
    return route, rows, count, '这条记录未保存分步输入候选' if missing_inputs else ''


def _model(name, provider=""):
    value = str(name or provider or "").lower()
    for token, label in (("deepseek", "DeepSeek"), ("clef", "Clef"), ("doubao", "豆包"),
                         ("qwen", "Qwen"), ("whisper", "Whisper"), ("sensevoice", "SenseVoice"),
                         ("fun", "FunASR"), ("volcengine", "火山语音"), ("vision", "系统文字识别")):
        if token in value:
            return label
    return _text(name) or _text(provider)


def _error(value):
    """Never render exception payloads, protocol JSON or stack traces."""
    original = str(value or "").strip()
    text = original.lower()
    # Preserve the actual validation reason rather than collapsing every failure
    # to "no result". HTTP bodies and traces are still confined to the record.
    http = re.search(r'\bHTTP\s+(\d{3})\b', original, re.IGNORECASE)
    if http:
        code = int(http[1])
        reason = ('认证失败，请检查模型服务配置' if code in (401, 403) else
                  '请求过于频繁，请稍后重试' if code == 429 else
                  '模型服务内部错误' if code >= 500 else '模型服务拒绝了请求')
        return f'{reason}（HTTP {code}）'
    for tokens, label in ((('超时', 'timeout'), '处理超时'),
                          (('权限', 'permission'), '未取得所需权限'),
                          (('api key', '401', '403'), '模型服务认证失败'),
                          (('429', '频率'), '模型服务繁忙'),
                          (('网络', '连接', 'connection'), '模型服务连接失败'),
                          (('取消', 'cancel'), '已取消'),
                          (('未完整', '截断', 'incomplete'), '模型输出不完整')):
        if any(token in text for token in tokens):
            return label
    # Application-authored errors are short Chinese explanations. Do not pass
    # through appended exception payloads, URLs, credentials or tracebacks.
    explanation = re.split(r'[\r\n{\[]|Traceback|https?://', original, maxsplit=1)[0].rstrip(' ：:')
    if re.search(r'[\u4e00-\u9fff]', explanation) and not re.search(
            r'api.?key|authorization|bearer|token\s*[=:]|password|secret', explanation, re.IGNORECASE):
        return explanation[:600]
    return '未生成可用结果' if text else ''


def _context(value):
    value = _dict(value)
    if not value:
        return ''
    if value.get('status') == 'unavailable':
        return '未取得可用上文'
    lines = []
    if value.get('scene'):
        lines.append('场景：' + _text(value['scene']))
    if value.get('topic'):
        lines.append('主题：' + _text(value['topic']))
    if value.get('context'):
        lines.append(_text(value['context']))
    speakers = {'self': '自己', 'other': '对方', 'assistant': '助手', 'user': '用户'}
    for message in value.get('messages', []):
        message = _dict(message)
        if message.get('text'):
            speaker = speakers.get(message.get('speaker'), '')
            lines.append((speaker + '：' if speaker else '') + _text(message['text']))
    if value.get('draft'):
        lines.append('未发送草稿：' + _text(value['draft']))
    if value.get('uncertainties'):
        lines.append('不确定信息：' + _text(value['uncertainties']))
    elif value.get('uncertain'):
        lines.append('部分内容无法确定')
    return '\n'.join(lines)


def _tasks(plan):
    labels = {**EDIT_TASK_LABELS, **LEGACY_EDIT_TASK_LABELS}
    return '、'.join(labels[k] for k in _dict(plan).get('tasks', []) if k in labels)


def _routed_classification(request):
    """Read model evidence even when body validation/incomplete output failed."""
    raw = _text(request.get('raw_output'))
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        payload = None
    if isinstance(payload, dict):
        raw = ''.join(_text(_dict(part).get('text'))
                      for item in _list(payload.get('output')) if isinstance(item, dict)
                      for part in _list(item.get('content')) if isinstance(part, dict)
                      and part.get('type') == 'output_text')
    match = re.match(r'^分类：([^\r\n]{1,160})(?:\r?\n|$)', raw)
    return '、'.join(name.strip() for name in match[1].split('、')) if match else ''


def _edit_classification(request, *, routed, legacy_plan=None):
    if routed and request.get('routed_edit_variant') in ROUTED_EDIT_BODY_VARIANTS:
        return '', ''
    labels = _tasks(request.get('edit_plan'))
    if labels:
        return labels, ''
    if routed:
        returned = _routed_classification(request)
        if returned:
            names = returned.split('、')
            valid = all(name in EDIT_TASK_LABELS.values() for name in names) and len(set(names)) == len(names)
            note = ('模型已返回类别，编辑结果未通过校验' if request.get('error') or request.get('status') == 'failed' else '')
            if not valid:
                note = ('旧版模型返回' if returned == '无可执行编辑' and request.get('status') == 'completed'
                        else '模型返回的类别不符合约定')
            return returned, note
        if request.get('status') == 'processing':
            return '正在分类…', ''
        # A record-level plan belongs only to the latest successful legacy call.
        if 'edit_plan' not in request and request.get('status') == 'completed' and not request.get('error'):
            labels = _tasks(legacy_plan)
            if labels:
                return labels, ''
        return '未取得分类' if request.get('error') or request.get('status') == 'failed' else '未记录分类', ''
    return '', ''


def _request_output(request):
    status = request.get('status')
    if request.get('error') or status == 'failed':
        return _error(request.get('error')) or '未生成可用结果'
    if status == 'processing':
        return '正在处理…'
    candidate = request.get('candidate_text')
    if isinstance(candidate, str):
        return candidate if candidate else '（输出为空）'
    # Read older saved results without exposing the surrounding response schema.
    raw = _text(request.get('raw_output'))
    try:
        parsed = json.loads(raw)
        body = _dict(parsed).get('modified_text')
        if isinstance(body, str):
            return body or '（输出为空）'
    except (ValueError, TypeError):
        if raw.startswith('分类：') and '\n正文：' in raw:
            return raw.split('\n正文：', 1)[1].lstrip('\n') or '（输出为空）'
        if raw and not raw.lstrip().startswith(('{', '[')):
            return raw
    return '已取消' if status == 'cancelled' else '未保存可读输出'


def _manual_edit_branches(request):
    names = {'fragment': '片段替换', 'full': '全文改写'}
    rows = []
    for branch in _list(request.get('branches')):
        branch = _dict(branch)
        name = branch.get('branch')
        if name not in names:
            continue
        won = branch.get('won') or name == request.get('winner_branch')
        status = '已选用' if won else {'valid': '通过校验', 'invalid': '未通过校验'}.get(branch.get('validation'), '')
        elapsed = branch.get('latency_s')
        detail = _error(branch.get('error')) or _text(branch.get('candidate_text'))
        if not detail and branch.get('validation') == 'valid':
            detail = '（空文本）'
        rows.append(dict(label=' · '.join(filter(None, (names[name], status))), detail=detail,
                         time=_duration(elapsed * 1000) if isinstance(elapsed, (int, float)) else ''))
    if not rows and request.get('winner_branch') in names:
        rows.append(dict(label=names[request['winner_branch']] + ' · 已选用', time='', detail=''))
    return rows


def _vocabulary_candidates(entries):
    lines = []
    for entry in _list(entries):
        hint = _dict(entry)
        word = _text(hint.get('word'))
        if not word:
            continue
        heard = _text(hint.get('heard'))
        previous = _text(hint.get('previous_asr'))
        line = f'{heard} → {word}' if heard else word
        if previous:
            line += f'（历史误识别：{previous}）'
        lines.append(line)
    return '\n'.join(lines)


def _polish_input_items(request, key):
    """Read the saved user message. The user's vocabulary may have changed since this request."""
    content = _text(_dict(request.get('input')).get('user_content'))
    plain = re.fullmatch(r'<语音转写>\n(.*)\n</语音转写>', content, re.DOTALL)
    if plain:
        return [dict(key=key + '_asr_final', title='听写原文', text=plain[1],
                     description='本次仅使用原文，没有纠错草稿或候选词。')]
    try:
        payload = _dict(json.loads(content))
    except ValueError:
        payload = {}
    def replacements(field):
        return '\n'.join(f'{pair[0]} → {pair[1]}' for pair in _list(payload.get(field))
                         if isinstance(pair, list) and len(pair) == 2 and all(isinstance(v, str) for v in pair))

    fields = [
        ('asr_final', '听写原文', _text(payload.get('asr_final'))),
        ('correction_draft', '本地纠错草稿', _text(payload.get('correction_draft'))),
        ('options', '草稿替换候选', replacements('options')),
        ('alternatives', '其他待核对的替换', replacements('alternatives')),
        ('personal_vocabulary', '个人热词候选', _vocabulary_candidates(payload.get('personal_vocabulary'))),
        ('glossary', '参考词表', '、'.join(_text(word) for word in _list(payload.get('glossary')))),
        ('verbatim', '原样保留的文字', '、'.join(_text(word) for word in _list(payload.get('verbatim')))),
    ]
    items = [dict(key=f'{key}_{field}', title=label, text=text or '无')
             for field, label, text in fields if field in payload]
    return items or [dict(key=key + '_unavailable', text='这条记录没有可读取的润色请求输入。')]


def history_details(directory: Path, record: dict) -> dict:
    mode, asr, evidence = (_dict(record.get(key)) for key in ('mode', 'asr', 'screen_evidence'))
    capture, preparation = (_dict(record.get(key)) for key in ('screen_capture', 'context_preparation'))
    trace = _dict(mode.get('router_trace'))
    if not trace:
        try:
            trace = _dict(json.loads(mode.get('router_output') or '{}'))
        except (ValueError, TypeError):
            pass
    requests = [r for r in _list(_dict(record.get('llm')).get('requests')) if isinstance(r, dict)]
    edit_record = (any((r.get('task_type') or r.get('mode')) == 'edit' for r in requests)
                   or any(mode.get(key) == 'edit' for key in ('user_intent', 'selected', 'task_type')))

    def item(key, text='', *, model='', latency=None, status='', **fields):
        return dict(key=key, text=text, metaText=' · '.join(v for v in (model, _duration(latency), status) if v),
                    **fields)

    def section(key, title, items=None, **fields):
        return dict(key=key, title=title, items=items or [], **fields)

    results, classifications, polish_inputs = [], [], []
    # Preserve each attempt's own classification and failure. A later successful
    # retry must not lend its plan to an earlier failed call.
    for index in reversed(range(len(requests))):
        request = requests[index]
        kind = request.get('task_type') or request.get('mode')
        key = 'llm_' + str(index)
        if kind == 'polish':
            title = '润色草稿与候选'
            if len(requests) > 1:
                title += f' · 请求 {index + 1}'
            polish_inputs.append(section(key + '_polish_input', title, _polish_input_items(request, key)))
        if edit_record and kind != 'edit':
            continue
        routing = request.get('routing_mode', mode.get('routing'))
        routed = routing == 'manual_routed_edit' and kind == 'edit'
        classification, note = _edit_classification(
            request, routed=routed, legacy_plan=mode.get('edit_plan') if index == len(requests) - 1 else None)
        model = _model(request.get('model'), request.get('provider'))
        latency = request.get('latency_ms')
        state = {'completed': '已完成', 'processing': '处理中', 'failed': '未完成', 'cancelled': '已取消'}.get(request.get('status'), '')
        failed = bool(request.get('error') or request.get('status') == 'failed')
        title = '编辑请求 ' + str(index + 1) if edit_record and len(requests) > 1 else ''
        if kind == 'polish' and len(requests) > 1:
            title = f'润色请求 {index + 1}'
        if routed and request.get('routed_edit_variant') == ROUTED_EDIT_HYBRID:
            path, timings, count, note = _hybrid_history(request)
            label = ROUTED_EDIT_VARIANT_LABELS[ROUTED_EDIT_HYBRID]
            if count:
                label += f' · {count} 次模型请求'
            elif path and request.get('status') == 'completed':
                label += ' · 本地完成'
                model = ''
            classifications.append(item(key + '_pipeline', path or label, title=title, model=model,
                                        description=label if path else '', pipelineSteps=timings,
                                        classificationNote=note))
        elif routed and request.get('routed_edit_variant') in ROUTED_EDIT_BODY_VARIANTS:
            classifications.append(item(key, ROUTED_EDIT_VARIANT_LABELS[request['routed_edit_variant']] + ' · 直接生成正文', title=title, model=model))
        elif classification:
            classifications.append(item(key, title=title, model=model,
                                        classificationText=classification, classificationNote=note))
        elif kind == 'edit':
            classifications.append(item(key, title=title, model=model))
        if kind == 'edit':
            flow = classifications[-1]
            saved_input = _dict(request.get('request_input')) or _dict(request.get('input'))
            inputs = [('instruction', '口述编辑指令', saved_input.get('utterance', saved_input.get('instruction'))),
                      ('source', '编辑前原文', saved_input.get('editable_text', saved_input.get('target_text')))]
            flow['editInputs'] = [dict(key=f'{key}_{field}', title=label, text=value or '（空文本）')
                                  for field, label, value in inputs if isinstance(value, str)]
            if routing == 'auto':
                flow['description'] = '按自动判断选定的编辑任务生成正文。'
            elif not routed:
                flow['description'] = '手动编辑会并行尝试片段替换和全文改写，选用先通过校验的结果。'
                flow['pipelineSteps'] = _manual_edit_branches(request)
            elif request.get('routed_edit_variant') not in ROUTED_EDIT_BODY_VARIANTS:
                flow['description'] = '同一次模型请求给出编辑分类和修改后的正文。'
        output = _request_output(request)
        other_outputs = []
        for branch in _list(request.get('branches')):
            branch = _dict(branch)
            text = branch.get('candidate_text')
            if (branch.get('validation') == 'valid' and isinstance(text, str)
                    and (text or '（输出为空）') != output and text not in other_outputs):
                other_outputs.append(text)
        alternatives = '\n\n'.join(f'其他结果 {i + 1}：\n' + (text or '（输出为空）') for i, text in enumerate(other_outputs))
        results.append(item(key, output, title=title, model=model, latency=latency, status=state,
                            errorText=(_error(request.get('error') or request.get('end_reason')) or '未记录具体失败原因') if failed else '',
                            outputVisible=not failed, alternativesText=alternatives,
                            description=' · '.join(v for v in (
                                '重新执行的编辑请求' if kind == 'edit' and request.get('reexecuted') else '',
                                ROUTED_EDIT_VARIANT_LABELS[normalize_routed_edit_variant(request.get('routed_edit_variant'))] if routed else '') if v)))

    route = []
    if mode.get('routing') == 'auto':
        task = mode.get('task_type') or trace.get('task')
        labels = _tasks(mode.get('edit_plan') or trace.get('edit_plan'))
        result = '听写' if task == 'dictation' else '编辑' + ('：' + labels if labels else '') if task == 'edit' else '尚未取得判断结果'
        if mode.get('router_error') or trace.get('error'):
            result = '路由判断失败：' + _error(mode.get('router_error') or trace.get('error'))
        route.append(item('decision', result, model=_model(mode.get('router_model') or trace.get('model')),
                          latency=mode.get('router_latency_ms')))
    if classifications:
        route.extend(classifications)
    elif edit_record and mode.get('routing') != 'auto':
        if mode.get('routing') == 'manual_routed_edit':
            route.append(item('edit_classification', classificationText='未取得分类',
                              classificationNote='本记录没有编辑模型调用结果'))
        else:
            route.append(item('decision', '手动选择编辑，未进行自动路由判断。'))

    state = preparation.get('status')
    if not preparation:
        prepared_text = '本次未记录 LLM 整理的 OCR。'
    elif not preparation.get('enabled', True) or state == 'disabled':
        prepared_text = '上文传入已关闭，本次未调用整理模型。'
    elif state == 'pending':
        prepared_text = '正在整理屏幕上文…'
    elif state == 'ok':
        prepared_text = _context(preparation.get('context')) or '未提取到有效上文'
    else:
        prepared_text = '未取得可用上文' + (' · ' + _error(preparation.get('error')) if preparation.get('error') else '')
    context_section = section('context_preparation', 'LLM 整理的 OCR', [item(
        'context_preparation', prepared_text, model=_model(preparation.get('model'), preparation.get('provider')),
        latency=preparation.get('latency_ms'))])

    screenshot = local_artifact(directory, evidence.get('screenshot_file'))
    if screenshot and screenshot.suffix != '.png':
        screenshot = None
    screenshot_url = screenshot.resolve().as_uri() if screenshot else ''
    caption = '录音开始时的窗口截图' if screenshot else '截图采集中' if capture.get('status') == 'pending' else '本次未留存截图'
    screenshot_section = section('screenshot', 'OCR 截图', kind='image', imageUrl=screenshot_url, caption=caption,
        errorText=_error(capture.get('reason')) if capture.get('status') == 'unavailable' else '')

    outcome = _dict(record.get('outcome'))
    outcome_label = {'collecting': '采集中', 'recognized': '已识别', 'applied': '已写入', 'confirm': '已确认',
                     'cancelled': '已取消', 'undone': '已撤回', 'native_undo_sent': '已发送撤销',
                     'apply_failed': '写入失败', 'abandoned': '未完成', 'interrupted': '已中断'}.get(outcome.get('status'), '')
    latest = requests[-1] if requests else {}
    latest_error = _error(latest.get('error') or latest.get('end_reason'))
    if (edit_record and (latest.get('task_type') or latest.get('mode')) == 'edit'
            and (latest.get('error') or latest.get('status') == 'failed')
            and outcome.get('status') in {'collecting', 'recognized', 'applied', 'confirm'}):
        outcome_label = '编辑未完成'
    outcome_error = _error(outcome.get('error'))
    if not outcome_error and outcome.get('status') in {'apply_failed', 'abandoned', 'interrupted'}:
        feedback = next((_dict(entry) for entry in reversed(_list(record.get('feedback')))
                         if _dict(entry).get('action') == outcome.get('status') and _dict(entry).get('error')), {})
        outcome_error = _error(feedback.get('error'))
    if outcome_error == latest_error:
        outcome_error = ''
    warning = ''
    if trace.get('warning'):
        warning = '判断结果不一致，本次按听写处理。' if (mode.get('task_type') or trace.get('task')) == 'dictation' else '自动判断存在不确定性，请核对结果。'

    sections = []
    if route:
        sections.append(section('decision', '编辑流程' if edit_record else '路由判断', route, warningText=warning))
    sections.extend(polish_inputs)
    if edit_record:
        if not results:
            results = [item('edit_result', '本次未取得编辑结果。')]
        sections.append(section('edit_result', '编辑结果与失败信息', results,
                                statusText=outcome_label, errorText=outcome_error))
    else:
        if results:
            sections.append(section('processing', '文字处理结果', results,
                                    statusText=outcome_label, errorText=outcome_error))
        if asr:
            sections.append(section('asr', '语音识别', [item('asr', _text(asr.get('final_text')) or
                (_error(asr.get('error')) if asr.get('error') else '未取得识别文字'),
                model=_model(asr.get('model'), asr.get('backend')), latency=asr.get('latency_ms'))],
                errorText=outcome_error if not results else ''))
        elif not results and outcome_error:
            sections.append(section('outcome', '失败信息', errorText=outcome_error))
        raw_ocr = '\n'.join(_text(_dict(line).get('text')) for line in _list(evidence.get('ocr_lines'))).strip()
        if capture or raw_ocr:
            sections.append(section('raw_ocr', '屏幕文字识别', [item('raw_ocr', raw_ocr or
                ('正在识别屏幕文字…' if capture.get('status') == 'pending' else
                 _error(capture.get('reason')) or '未取得屏幕文字'),
                model='系统文字识别', latency=capture.get('ocr_ms'))]))
    preview = _dict(record.get('dictation_preview'))
    if preview:
        reason = preview.get('reason', '')
        reasons = {
            'next_sentence': '已开始下一句', 'user_input': '键盘或鼠标已接管',
            'target_changed': '输入框、原句或光标发生变化', 'mode_changed': '已切换润色方式',
            'caret_unavailable': '无法确认光标位置或前台输入框', 'range_unverified': '无法核对本句替换范围',
            'unchanged': '结果与原句相同', 'empty': '模型返回空文字',
            'multiple_lines': '模型返回多行', 'structured_output': '模型返回了结构化数据',
            'preview_unavailable': '无法在光标旁完整显示', 'write_unconfirmed': '替换未通过写入校验',
            'no_write_receipt': '未收到写入回执', 'generation_failed': '模型调用或上下文准备失败',
            'closed': '应用已退出', 'disconnected': '输入法连接已断开', 'applied': '已验证替换',
            'cancel': '用户撤销', 'end_input': '本句已发送或输入已结束', 'stroke_update': '已开始笔画输入',
            'redo': '已重做', 'retry_edit': '已重新编辑', 'input_notice': '输入提示已接管', 'reset': '输入会话已重置'}
        generation = {'pending': '等待生成回执', 'completed': '已生成', 'not_started': '未开始模型调用',
                      'failed': '生成失败', 'closed_without_result': '退出时尚无生成结果'}.get(preview.get('generation'), '未记录')
        lines = [generation]
        for key, label in (('model_ms', '模型调用'), ('elapsed_ms', '定稿至生成结束'),
                           ('shown_after_ms', '定稿至显示'), ('eligible_ms', '建议有效时间')):
            value = preview.get(key)
            if isinstance(value, (int, float)):
                lines.append(f'{label} {value / 1000:.2f} 秒')
        if preview.get('in_time') is False:
            lines.append('未在有效期内生成')
        elif reason == 'next_sentence' and preview.get('generation') in {'pending', 'not_started'}:
            lines.append('下一句开始时尚无生成结果')
        lines.append('预览已显示' if preview.get('shown') else '预览未显示')
        if preview.get('accept_requested'):
            lines.append('用户已下滑')
        lines.append('已采用' if preview.get('applied') is True else
                     '是否采用尚无回执' if preview.get('applied') is None else '未采用')
        if reason:
            lines.append(('规则拦截 · ' if preview.get('rule_blocked') else '') + reasons.get(reason, reason))
        error = preview.get('generation_error') or preview.get('detail')
        if error:
            lines.append(str(error))
        output = preview.get('output')
        preview_items = [
            item('preview_status', ' · '.join(lines)),
            item('preview_output', output if output else '（空文本）' if output == '' else '（无生成结果）',
                 description='模型生成结果', model=preview.get('model', ''))]
        if 'personal_vocabulary' in preview:
            preview_items.append(item('preview_vocabulary', _vocabulary_candidates(preview['personal_vocabulary']) or '无',
                                      title='个人热词候选'))
        elif preview.get('generation') in {'completed', 'failed'}:
            preview_items.append(item('preview_vocabulary', '这条记录没有保存候选词。', title='个人热词候选'))
        sections.append(section('dictation_preview', '自动润色预览', preview_items))

    sections.append(screenshot_section)
    if preparation or edit_record:
        sections.append(context_section)
    seen_saved = set()
    for request in requests:
        saved = _dict(request.get('saved_context_snapshot'))
        if not saved:
            continue
        capture_id = saved.get('capture_id') or str(request.get('request_id'))
        if capture_id in seen_saved:
            continue
        seen_saved.add(capture_id)
        image = local_artifact(directory, saved.get('screenshot_file'))
        image_url = image.resolve().as_uri() if image and image.suffix == '.png' else ''
        key = 'saved_context_' + str(request.get('request_id'))
        copied = saved.get('source') == 'copied_text'
        if not copied:
            sections.append(section(key + '_image', '本次编辑的保存截图参考', kind='image',
                imageUrl=image_url, caption=saved.get('captured_at', ''),
                errorText=_error(saved.get('screenshot_error'))))
        text = (saved.get('text') if saved.get('status') == 'ok' else
                '正在处理保存的截图…' if saved.get('status') == 'processing' else
                saved.get('reason') or '没有可用的保存截图上下文')
        cleanup = _dict(saved.get('cleanup'))
        sections.append(section(key + '_text', '本次编辑的复制文本参考' if copied else '保存截图 · LLM 清理后的文字', [item(
            key, text or '清理后没有完整内容', model=_model(cleanup.get('model'), cleanup.get('provider')),
            latency=cleanup.get('latency_ms'))]))
    return {'summary': ' · '.join(v for v in ({'auto': '自动判断', 'manual_routed_edit': '手动＋编辑路由'}.get(mode.get('routing'), '手动转换'), outcome_label) if v),
            'outcomeError': outcome_error, 'outcomeTitle': outcome_label or '本次处理未完成',
            'warningText': warning, 'screenshotUrl': screenshot_url, 'screenshotText': caption, 'sections': sections}
