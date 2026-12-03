import QtQuick

Rectangle {
    id: card
    objectName: "voiceGuideCard"
    property var hint: ({})
    property real widthLimit: 280
    implicitWidth: Math.min(280, widthLimit)
    implicitHeight: 72
    radius: 12
    color: "#F8FAFF"
    border.color: "#B4C3E6"
    Accessible.role: Accessible.StaticText
    Accessible.name: [hint.title, hint.alternative, hint.detail].filter(Boolean).join("，")
    TextMetrics {
        id: headings
        font: instruction.font
        text: [card.hint.title, card.hint.alternative].filter(Boolean).join("　")
    }
    Text {
        id: instruction
        objectName: "currentInstruction"
        x: 12; y: 8
        width: parent.width - 24
        text: card.hint.alternative && headings.advanceWidth > width
              ? card.hint.title + "\n" + card.hint.alternative : headings.text
        textFormat: Text.PlainText
        color: "#163BB0"
        font.pixelSize: 18; font.weight: Font.DemiBold
        lineHeightMode: Text.FixedHeight; lineHeight: 21
    }
    Text {
        objectName: "instructionDetail"
        anchors.left: instruction.left; anchors.top: instruction.bottom
        anchors.topMargin: 4
        width: instruction.width
        text: card.hint.detail || ""
        textFormat: Text.PlainText; wrapMode: Text.Wrap
        color: "#425571"; font.pixelSize: 13
        lineHeightMode: Text.FixedHeight; lineHeight: 16
    }
}
