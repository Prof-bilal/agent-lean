import QtQuick

Item {
    id: icon
    property color color: "white"
    implicitWidth: 18
    implicitHeight: 18

    Rectangle {
        x: icon.width * 0.12
        y: icon.height * 0.12
        width: icon.width * 0.57
        height: width
        radius: width / 2
        color: "transparent"
        border.color: icon.color
        border.width: 1.5
    }
    Rectangle {
        x: icon.width * 0.58
        y: icon.height * 0.55
        width: icon.width * 0.35
        height: 1.6
        radius: 1
        color: icon.color
        rotation: 45
        transformOrigin: Item.Left
    }
}
