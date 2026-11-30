"""Render independently held-out layout comparisons with Matplotlib."""
import json
import argparse
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data/diagnostics/stroke-layout-correction'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory',type=Path,default=OUT)
    parser.add_argument('--title',default='留出采集会话：笔画相对布局校正')
    args=parser.parse_args();output=args.directory
    data=json.loads((output/'plot-data.json').read_text(encoding='utf-8'))
    plt.rcParams.update({'font.family':'Microsoft YaHei','axes.unicode_minus':False,'font.size':10})
    fig,axes=plt.subplots(len(data),3,figsize=(12,14),layout='constrained')
    colors=['#286f8e','#d67936','#54834a','#954f79','#867039','#4261ac']
    for i,row in enumerate(data):
        allpoints=np.vstack([p for k in ('reference','raw','corrected') for p in row[k]])
        extent=max(abs(allpoints.min()),abs(allpoints.max()))*1.15
        for j,key in enumerate(('reference','raw','corrected')):
            ax=axes[i,j]
            for k,stroke in enumerate(row[key]):
                p=np.array(stroke);color=colors[k%len(colors)]
                ax.plot(p[:,0],p[:,1],color=color,lw=2.4)
                ax.scatter(*p[0],color=color,s=15)
                ax.annotate(str(k+1),p[0],xytext=(4,4),textcoords='offset points',fontsize=8,color=color)
            ax.set(xlim=(-extent,extent),ylim=(extent,-extent),aspect='equal')
            ax.grid(alpha=.16);ax.spines[['top','right']].set_visible(False)
            label={'reference':'标准字形（仅作评估参考）','raw':f"校正前  RMSE={row['raw_error']:.3f}",
                   'corrected':f"校正后  RMSE={row['corrected_error']:.3f}"}[key]
            ax.set_title(f"{row['character']} · {label}",fontsize=10)
            if j==2:ax.set_xlabel('模型：'+row['model'],fontsize=8)
    fig.suptitle(args.title+'\n按校正后误差第 10 / 40 / 70 / 95 百分位抽取；每行相同坐标尺度',fontsize=15)
    fig.savefig(output/'heldout-layouts.png',dpi=170)
    fig.savefig(output/'heldout-layouts.pdf')
    plt.close(fig)


if __name__=='__main__':main()
