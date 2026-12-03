import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: account
    required property var profile
    property bool editing: false
    property bool confirming: false
    readonly property bool writing: editing || !profile.signedIn
    objectName: "accountPreferencesPage"
    spacing: 16
    FigmaTheme { id: theme }
    function resetDraft() {
        editing = false
        confirming = false
        nameField.text = profile.signedIn ? profile.displayName : ""
        mailField.text = profile.signedIn ? profile.email : ""
    }
    function editProfile() {
        resetDraft()
        editing = true
        nameField.forceActiveFocus()
    }
    onVisibleChanged: if (visible && profile) resetDraft()
    Connections { target: account.profile; function onChanged() { account.resetDraft() } }
    FigmaFormGroup {
        title: account.profile.signedIn ? "个人资料" : "登录个人账户"
        FigmaFormRow {
            title: "用户名"
            Label { visible: !account.writing; Layout.alignment: Qt.AlignRight; text: account.profile.displayName; textFormat: Text.PlainText; color: theme.text }
            FigmaTextField { id: nameField; objectName: "accountNameField"; visible: account.writing; Layout.fillWidth: true; maximumLength: 28; hintText: "用户名"; onAccepted: mailField.forceActiveFocus() }
        }
        FigmaFormRow {
            title: "电子邮箱"
            Label { visible: !account.writing; Layout.fillWidth: true; horizontalAlignment: Text.AlignRight; text: account.profile.email || "未填写"; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere; color: theme.text }
            FigmaTextField { id: mailField; objectName: "accountEmailField"; visible: account.writing; Layout.fillWidth: true; hintText: "name@example.com"; onAccepted: if (save.enabled) save.clicked() }
        }
        FigmaFormRow {
            visible: account.profile.signedIn; title: "手机号"
            Label { Layout.alignment: Qt.AlignRight; text: "未绑定"; color: theme.muted }
        }
        RowLayout {
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            FigmaAction { objectName: "accountEditButton"; visible: !account.writing; text: "编辑资料"; onClicked: account.editProfile() }
            FigmaAction { visible: account.editing && account.profile.signedIn; text: "取消"; onClicked: account.resetDraft() }
            FigmaAction { id: save; objectName: "accountSaveButton"; visible: account.writing; enabled: nameField.text.trim().length > 0 && mailField.text.trim().length > 0
                text: account.profile.signedIn ? "保存修改" : "登录"; primary: true
                onClicked: { account.profile.save(nameField.text.trim(), mailField.text.trim()); account.resetDraft() } }
        }
    }
    FigmaFormGroup {
        visible: account.profile.signedIn; title: "账户管理"
        FigmaFormRow {
            title: "当前账户"; description: account.confirming ? "确定退出当前账户？" : "已登录"
            RowLayout {
                Layout.alignment: Qt.AlignRight
                FigmaAction { visible: account.confirming; text: "取消"; onClicked: account.confirming = false }
                FigmaAction { objectName: "accountSignOutButton"; text: account.confirming ? "确认退出" : "退出账户"
                    onClicked: { if (account.confirming) { account.profile.signOut(); account.resetDraft() } else account.confirming = true } }
            }
        }
    }
}
