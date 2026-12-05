import QtQuick
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

BarWidget {
    id: root
    moduleName: "shaggyrs6.service-outages"
    readonly property bool opened: dashboard.item ? dashboard.item.opened : false
    readonly property bool popoutSwitchClosing: dashboard.item ? dashboard.item.popoutSwitchClosing : false
    implicitWidth: button.implicitWidth
    implicitHeight: button.implicitHeight

    function open() { if (dashboard.item) dashboard.item.open() }
    function close() { if (dashboard.item) dashboard.item.close() }
    function activate() {
        if (opened) close()
        else open()
    }
    function closeForPopoutSwitch() { if (dashboard.item) dashboard.item.closeForPopoutSwitch() }
    function attach() {
        if (!dashboard.item) return
        dashboard.item.bar = root.bar
        dashboard.item.ownerWidget = root
        dashboard.item.anchorItem = button
    }
    onBarChanged: attach()

    Loader {
        id: dashboard
        source: Qt.resolvedUrl("Dashboard.qml")
        visible: false
        onLoaded: root.attach()
    }
    BarIconButton {
        id: button
        bar: root.bar
        anchors.fill: parent
        readonly property var indicator: dashboard.item ? dashboard.item.indicator : null
        tooltipText: indicator ? "Omarchy Canary · " + indicator.detail : "Omarchy Canary"
        activeFocusOnTab: true
        Accessible.role: Accessible.Button
        Accessible.name: tooltipText.split("\n")[0]
        Accessible.description: root.opened ? "Closes the Canary panel" : "Opens the Canary panel"
        Accessible.focusable: true
        Accessible.onPressAction: root.activate()
        Keys.onReturnPressed: root.activate()
        Keys.onEnterPressed: root.activate()
        Keys.onSpacePressed: root.activate()
        iconComponent: Component {
            Item {
                CanaryMark {
                    anchors.fill: parent
                    indicator: button.indicator
                    foreground: button.foreground
                    surfaceColor: Commons.Color.bar.background
                    baseColor: Commons.Color.background
                    visualSize: button.visualIconSize
                }
            }
        }
        onPressed: function(mouseButton) {
            if (mouseButton === Qt.LeftButton) root.activate()
        }
    }
}
