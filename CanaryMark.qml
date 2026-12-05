import QtQuick

Canvas {
    id: mark

    property var indicator: null
    required property color foreground
    required property color surfaceColor
    required property color baseColor
    property real visualSize: Math.min(width, height)
    readonly property bool outline: level === "neutral"
    readonly property bool stale: !!indicator?.stale
    readonly property string badge: {
        if (level === "unknown") return "?"
        const count = indicator?.affectedCount || 0
        if (count > 0 && visualSize < 16) return count === 1 ? "!" : "!!"
        return count > 9 ? "9+" : count > 0 ? String(count) : ""
    }

    function luminance(color) {
        const channels = [color.r, color.g, color.b].map(channel =>
            channel <= 0.04045 ? channel / 12.92 : Math.pow((channel + 0.055) / 1.055, 2.4))
        return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    }

    function contrast(first, second) {
        return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05)
    }

    function statusColor(background, lightInk, darkInk) {
        const lightContrast = contrast(background, luminance(lightInk))
        const darkContrast = contrast(background, luminance(darkInk))
        if (Math.max(lightContrast, darkContrast) < 3)
            return contrast(background, 1) > contrast(background, 0) ? "#ffffff" : "#000000"
        return lightContrast >= darkContrast ? lightInk : darkInk
    }

    readonly property string level: indicator ? indicator.level : "neutral"
    readonly property real backgroundLight: {
        const surface = surfaceColor
        const base = baseColor
        return mark.luminance(Qt.rgba(
            surface.r * surface.a + base.r * (1 - surface.a),
            surface.g * surface.a + base.g * (1 - surface.a),
            surface.b * surface.a + base.b * (1 - surface.a), 1))
    }
    readonly property color confirmationColor: mark.statusColor(backgroundLight, Qt.color("#b3a0e8"), Qt.color("#6a4fc2"))
    readonly property color canaryColor: {
        switch (level) {
        case "green": return mark.statusColor(backgroundLight, Qt.color("#7fce8e"), Qt.color("#2e7d44"))
        case "amber": return mark.statusColor(backgroundLight, Qt.color("#f0b65a"), Qt.color("#9a6200"))
        case "red": return mark.statusColor(backgroundLight, Qt.color("#f47777"), Qt.color("#c4352f"))
        case "unknown": return confirmationColor
        default: return mark.contrast(backgroundLight, mark.luminance(foreground)) >= 3
            ? foreground : mark.statusColor(backgroundLight, Qt.color("white"), Qt.color("black"))
        }
    }

    onCanaryColorChanged: requestPaint()
    onConfirmationColorChanged: requestPaint()
    onOutlineChanged: requestPaint()
    onStaleChanged: requestPaint()
    onBadgeChanged: requestPaint()
    onVisualSizeChanged: requestPaint()

    onPaint: {
        const ctx = getContext("2d")
        ctx.reset()
        const size = Math.min(width, height)
        ctx.translate((width - size) / 2, (height - size) / 2)
        ctx.scale(size / 24, size / 24)
        ctx.fillStyle = canaryColor
        ctx.strokeStyle = canaryColor
        ctx.lineJoin = "round"

        // A side-on songbird with a short beak and an angled tail.
        ctx.beginPath()
        ctx.moveTo(2, 16.8)
        ctx.lineTo(6.7, 12.5)
        ctx.bezierCurveTo(8.2, 10.2, 11.3, 10.1, 13.2, 10)
        ctx.bezierCurveTo(13.2, 7.6, 14.6, 5.8, 16.9, 5.8)
        ctx.bezierCurveTo(18.6, 5.8, 19.8, 6.7, 20.2, 8.1)
        ctx.lineTo(23, 9.4)
        ctx.lineTo(20.2, 10.5)
        ctx.bezierCurveTo(19.9, 14.9, 16.7, 17.8, 12.3, 17.8)
        ctx.bezierCurveTo(10.1, 17.8, 8.5, 17.4, 7, 16.8)
        ctx.lineTo(2.7, 18.4)
        ctx.closePath()
        if (outline) {
            ctx.lineWidth = 1.8
            ctx.stroke()
        } else {
            ctx.fill()
        }

        ctx.lineWidth = 1.6
        ctx.lineCap = "round"
        ctx.beginPath()
        ctx.moveTo(13, 17)
        ctx.lineTo(14.4, 20.2)
        ctx.lineTo(17, 20.2)
        ctx.stroke()

        if (!outline) ctx.globalCompositeOperation = "destination-out"
        ctx.beginPath()
        ctx.arc(17.6, 8.7, 0.9, 0, Math.PI * 2)
        ctx.fill()
        ctx.lineWidth = 1.25
        ctx.beginPath()
        ctx.moveTo(9.1, 14.4)
        ctx.quadraticCurveTo(12.4, 15.2, 15.2, 12.6)
        ctx.stroke()
        ctx.globalCompositeOperation = "source-over"
        if (badge) {
            ctx.fillStyle = canaryColor
            ctx.beginPath()
            ctx.arc(6, 6, 5.6, 0, Math.PI * 2)
            ctx.fill()
            const inkLight = mark.luminance(canaryColor)
            ctx.fillStyle = mark.contrast(inkLight, 0) >= mark.contrast(inkLight, 1) ? "black" : "white"
            if (badge === "!" || badge === "!!") {
                for (let i = 0; i < badge.length; i++) {
                    const x = 4.9 + (i - (badge.length - 1) / 2) * 3.6
                    ctx.fillRect(x, 2.4, 2.2, 5)
                    ctx.fillRect(x, 8.6, 2.2, 1.8)
                }
            } else if (badge === "?" && visualSize < 16) {
                ctx.strokeStyle = ctx.fillStyle
                ctx.lineWidth = 2
                ctx.beginPath()
                ctx.moveTo(3.7, 4.1)
                ctx.bezierCurveTo(3.7, 1.4, 8.5, 1.7, 8.5, 4.1)
                ctx.bezierCurveTo(8.5, 5.8, 5.8, 5.8, 5.8, 7.3)
                ctx.stroke()
                ctx.fillRect(4.8, 8.7, 2, 1.9)
            } else {
                ctx.font = badge.length > 1 ? "bold 7px sans-serif" : "bold 10px sans-serif"
                ctx.textAlign = "center"
                ctx.textBaseline = "middle"
                ctx.fillText(badge, 6, 6.6)
            }
        }
        if (stale) {
            ctx.beginPath()
            ctx.strokeStyle = confirmationColor
            ctx.lineWidth = 1.9
            ctx.arc(badge ? 21 : 6, badge ? 3 : 5.5, badge ? 2.1 : 3.5, 0, Math.PI * 2)
            ctx.stroke()
        }
    }
}
