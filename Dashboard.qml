pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import Quickshell.Io
import Quickshell.Networking
import qs.Commons
import qs.Commons as Commons
import qs.Ui

Panel {
    id: root
    moduleName: "shaggyrs6.service-outages"
    manageIpc: false
    property var anchorItem
    property var ownerWidget
    property var dataModel: ({rows: [], connection: "unchecked"})
    property string page: "favourites"
    property string originalGroup: ""
    property var originalMembers: []
    property var groupMembers: []
    property bool confirmDelete: false
    property string detailService: ""
    property string detailReturn: "favourites"
    property var timeline: []
    property string qrSource: ""
    property string qrUrl: ""
    property var importPreview: null
    property string exportedPath: ""
    property string candidate: ""
    property string candidateName: ""
    property string feedback: ""
    property string pauseId: ""
    property bool deviceMode: false
    property string removeTarget: ""
    readonly property var failedTargets: (dataModel.targets || []).filter(target =>
        target.healthy === false && target.misses >= 2 && nowSeconds - target.checked <= 900)
    property int healthDays: 7
    readonly property var summary: dataModel.health?.[String(healthDays)] || ({})
    property string sessionId: String(Date.now()) + "-" + Math.random()
    readonly property bool watching: !!dataModel.recordHealth && (opened || !!dataModel.background)
    readonly property string observation: watching ? connectivity + "/" + (dataModel.attempt || 0) : ""
    property bool firstTargetPoll: false
    property bool observationPending: false
    onObservationChanged: {
        if (observation) Qt.callLater(root.observeConnection)
        else sessionId = String(Date.now()) + "-" + Math.random()
    }
    readonly property var suggestions: {
        const saved = dataModel.groups || {}
        const presets = [
            {name: "Development", ids: ["github", "cloudflare", "openai", "claude", "router", "grok", "gcp", "azure", "aws"]},
            {name: "Gaming", categories: ["Gaming"], ids: ["discord", "twitch"]},
            {name: "Home", categories: ["Power & utilities", "Internet & mobile"]},
            {name: "Money", categories: ["Banking", "Payments"]},
            {name: "Work", ids: ["workspace", "slack", "zoom", "m365", "outlook", "teams"]}
        ]
        return presets.filter(p => !saved[p.name]).map(p => ({
            name: p.name,
            members: dataModel.rows.filter(r => (r.alert || r.favourite)
                && (p.ids?.includes(r.id) || p.categories?.includes(r.category))).map(r => r.id)
        })).filter(p => p.members.length >= 2)
    }

    function duration(seconds) {
        const minutes = Math.floor((seconds || 0) / 60)
        if (!minutes) return Math.floor(seconds || 0) + " sec"
        return minutes < 60 ? minutes + " min" : Math.floor(minutes / 60) + " hr " + minutes % 60 + " min"
    }

    function startTarget(kind) {
        deviceMode = kind === "device"
        targetName.clear()
        targetAddress.clear()
        page = "new-target"
        targetName.forceActiveFocus()
    }

    function observeConnection() {
        if (!watching) return
        observationPending = healthWorker.running
        if (observationPending) return
        healthWorker.command = ["python3", helper, "observe", connectivity, sessionId]
        healthWorker.running = true
    }

    function checkTargets(operation, key) {
        if (targetWorker.running) return
        const command = ["python3", helper, operation, connectivity, sessionId]
        if (key) command.push(key)
        targetWorker.command = command
        targetWorker.running = true
    }

    onPageChanged: {
        removeTarget = ""
        feedback = ""
        if (page !== "transfer") importPreview = null
        if (page !== "custom") candidate = ""
        if (page !== "history") timeline = []
        if (page !== "qr") qrSource = ""
        if (mainScroll && mainScroll.contentItem) mainScroll.contentItem.contentY = 0
    }
    property string query: ""
    property string serviceCategory: ""
    property string serviceKind: ""
    readonly property var coverage: coverageFor(dataModel.rows)
    readonly property var categoryOptions: ["All categories"].concat(dataModel.categories || [])
    property string countryQuery: ""
    property bool browseCountries: false
    property string addedServiceId: ""
    property string removingServiceId: ""
    property string componentServiceId: ""
    property string componentReturnPage: "favourites"
    property string componentQuery: ""
    property var componentChoices: null
    property var selectedComponents: []
    property bool recoveriesExpanded: false
    property bool maintenanceExpanded: false
    property bool openPending: false
    readonly property string connectivity: connectivityName(Networking.connectivity)
    readonly property real failedFeedBatch: failedFeedBatchAt(dataModel)
    property real recheckedBatch: 0
    property real recheckStarted: 0
    property string recheckResult: "unknown"
    onFailedFeedBatchChanged: Qt.callLater(root.recheckConnectivity)
    onOpenedChanged: if (opened) Qt.callLater(root.recheckConnectivity)
    readonly property string pollNetwork: {
        if (connectivity === "none" || connectivity === "portal")
            return "offline"
        if (connectivity === "limited") return "limited"
        return "unknown"
    }
    property bool sawConnectionLoss: false
    onConnectivityChanged: {
        if (connectivity === "full") {
            if (sawConnectionLoss) {
                if (failedFeedBatch) {
                    recheckedBatch = failedFeedBatch
                    recheckResult = "full"
                }
                if (dataModel.background) reconnectTimer.restart()
            }
            Qt.callLater(root.recheckConnectivity)
            sawConnectionLoss = false
        } else {
            reconnectTimer.stop()
            if (connectivity !== "unknown") sawConnectionLoss = true
        }
    }
    readonly property var recentRecoveries: (dataModel.recoveries || []).filter(
        entry => nowSeconds - entry.at < 86400)
    readonly property var upcomingMaintenance: (dataModel.upcomingMaintenance || []).filter(
        entry => entry.start > nowSeconds && nowSeconds - entry.checked <= 3600)
    property string removalReturnPage: "favourites"
    readonly property bool settings: page === "settings"
    readonly property bool showingStatusKey: page === "status-key"
    readonly property bool directory: page === "directory"
    readonly property bool pickingCountry: page === "country"
    readonly property bool addingCustom: page === "custom"
    readonly property bool confirmingRemoval: page === "remove"
    readonly property bool pickingComponents: page === "components"
    readonly property var componentService: dataModel.rows.find(row => row.id === componentServiceId)
    readonly property var addedService: dataModel.rows.find(row => row.id === addedServiceId)
    readonly property var removingService: dataModel.rows.find(row => row.id === removingServiceId)
    readonly property string countryLabel: (dataModel.countries || {})[dataModel.country] || "United States"
    readonly property bool searchingCountries: countryQuery.trim().length > 0
    readonly property bool alertsPaused: dataModel.snoozeUntil > nowSeconds
    readonly property real quietUntil: dataModel.quiet ? quietHoursEnd(nowSeconds, dataModel.quietStart, dataModel.quietEnd) : 0
    readonly property string alertMuteText: {
        if (alertsPaused) return "Alerts paused until " + shortTime(dataModel.snoozeUntil)
        if (!dataModel.rows.some(row => row.alert)) return ""
        return quietUntil ? "Quiet hours active until " + shortTime(quietUntil) : ""
    }
    readonly property var affectedServices: incidentServices(dataModel.rows, nowSeconds, false)
    readonly property var lastKnownServices: incidentServices(dataModel.rows, nowSeconds, true)
    readonly property var incidentServiceIds: affectedServices.concat(lastKnownServices).map(row => row.id)
    readonly property var verdict: verdictFor(dataModel, connectivity, nowSeconds,
        recheckedBatch === failedFeedBatch ? recheckResult : "unknown")
    readonly property bool backgroundNeeded: !dataModel.background && dataModel.rows.some(row => row.alert)
    readonly property var matchingCountries: {
        if (!pickingCountry) return []
        const countries = dataModel.countries || {}
        const term = searchText(countryQuery.trim())
        const aliases = {GB: ["uk", "great britain"], US: ["usa", "america"], TR: ["turkey"]}
        const codes = Object.keys(countries)
        const exact = codes.find(code => code.toLowerCase() === term || (aliases[code] || []).includes(term))
        if (exact) return [exact]
        const choices = searchingCountries || browseCountries ? codes : dataModel.providerCountries || []
        return choices.filter(code => (code !== "global" || searchingCountries)
            && searchText(countries[code]).includes(term))
            .sort((a, b) => countries[a].localeCompare(countries[b]))
    }
    readonly property var visibleServices: {
        if (!directory && root.page !== "favourites") return []
        if (!directory) return dataModel.rows.filter(row => (row.favourite || row.alert || (dataModel.showAll && row.inDirectory))
            && !incidentServiceIds.includes(row.id))
        const term = searchText(query.trim())
        return dataModel.rows.filter(row => row.inDirectory
            && (!serviceKind || row.kind === serviceKind)
            && (!serviceCategory || row.category === serviceCategory) && searchText(
            [row.name, row.sourceLabel, row.status].concat(row.aliases || []).join(" ")).includes(term))
    }
    property string errorMessage: ""
    property bool testAlertSent: false
    property var updateResult: null
    property real nowSeconds: Date.now() / 1000
    property int previewStep: 0
    readonly property var indicator: {
        if (!previewTimer.running) return serviceIndicator(dataModel.rows, nowSeconds)
        const step = previewStep % 7
        const count = step === 3 ? 3 : step === 6 ? 2 : step > 0 ? 1 : 0
        const rows = ["Example service A", "Example service B", "Example service C"].slice(0, count).map(
            (name, index) => ({
                name, alert: true, checked: nowSeconds,
                healthKnown: step !== 4 && !(step === 6 && index === 1),
                active: step === 2 || step === 3 || (step === 6 && index === 0),
                missingActive: step === 5,
                cachedActive: step === 6 && index === 1
            }))
        const sample = serviceIndicator(rows, nowSeconds)
        sample.detail = "Preview · " + sample.detail
        return sample
    }

    function previewColours() {
        previewStep = 0
        previewTimer.restart()
    }

    Timer {
        id: previewTimer
        interval: 8000
        repeat: true
        onTriggered: {
            root.previewStep += 1
            if (root.previewStep >= 14) stop()
        }
    }

    function coverageFor(rows) {
        return {
            alerts: rows.filter(row => row.kind === "feed" && row.alert).length,
            favourites: rows.filter(row => row.favourite).length,
            manual: rows.filter(row => row.favourite && row.kind === "link").length
        }
    }

    function hasCurrentStatus(row, now) {
        return row.healthKnown && now - row.checked <= 900
    }

    function incidentServices(rows, now, lastKnown) {
        return rows.filter(row => (row.alert || row.favourite) && (lastKnown
            ? row.cachedActive && !hasCurrentStatus(row, now)
            : row.active && hasCurrentStatus(row, now)))
    }

    function incidentCardStatus(row, now, lastKnown) {
        if (lastKnown) {
            return row.checkSucceeded
                ? "Last known · status check is stale"
                : "Last known · status feed unavailable"
        }
        if (row.checked && now - row.checked > 900) return "Status unknown · last check is stale"
        return row.status
    }

    function serviceLinkLabel(row) {
        if (row.kind === "feed") return row.noticeOnly ? "Public notices" : "Status page"
        switch (row.sourceLabel) {
        case "Provider status page": return "Status page"
        case "Provider support": return "Support page"
        case "Provider diagnostics": return "Diagnostics"
        case "Provider status and support": return "Status and support"
        case "Provider fault reporting": return "Fault reporting"
        case "Provider maintenance notices":
        case "Official maintenance notices": return "Maintenance notices"
        case "Provider known issues": return "Known issues"
        case "Community outage reports":
        case "Network outage reports": return "Outage reports"
        case "Community status dashboard": return "Status dashboard"
        case "Provider outage checker":
            return (row.status || "").toLowerCase().includes("outage map") ? "Outage map" : "Outage checker"
        default: return "Provider page"
        }
    }

    function serviceIndicator(rows, now) {
        const selected = rows.filter(row => row.alert)
        const known = selected.filter(row => hasCurrentStatus(row, now))
        const affected = known.filter(row => row.active)
        const affectedFavourites = incidentServices(rows, now, false).filter(row => !row.alert).length
        const awaiting = known.filter(row => row.missingActive)
        const notices = selected.filter(row => row.noticeOnly && row.checkSucceeded && now - row.checked <= 900)
        const unknown = selected.filter(row => !known.includes(row) && !notices.includes(row))
        const stale = selected.filter(row => row.missingActive || row.cachedActive && !known.includes(row)).length
        let level = "neutral"
        let detail = "No services selected for alerts"
        if (selected.length) {
            if (affected.length) {
                level = affected.length === 1 ? "amber" : "red"
                detail = affected.length === 1 ? "1 alert-enabled service affected"
                    : affected.length + " alert-enabled services affected"
                if (unknown.length) detail += " · " + unknown.length + " without current status"
            } else if (unknown.length) {
                level = "unknown"
                const count = unknown.length
                detail = "Status unavailable for " + count + (count === 1 ? " selected service" : " selected services")
            } else if (awaiting.length) {
                detail = "Feeds checked · previous incidents awaiting confirmation"
            } else if (known.length) {
                level = "green"
                detail = notices.length ? "No active incidents reported by selected status feeds"
                    : "No active incidents reported for selected services"
            } else {
                detail = "Public notices checked"
            }
        }
        if (stale) detail += " · " + stale + (stale === 1 ? " cached incident feed" : " cached incident feeds")
        if (notices.length && (level !== "neutral" || awaiting.length))
            detail += "\nPublic notice feeds checked: " + notices.length
        const affectedLimit = unknown.length ? 5 : 6
        const unknownLimit = 6 - Math.min(affected.length, affectedLimit)
        for (const row of affected.slice(0, affectedLimit))
            detail += "\n" + row.name
        if (affected.length > affectedLimit)
            detail += "\n+" + (affected.length - affectedLimit) + " more affected · open Canary for details"
        for (const row of unknown.slice(0, unknownLimit))
            detail += "\nUnavailable: " + row.name
        if (unknown.length > unknownLimit)
            detail += "\n+" + (unknown.length - unknownLimit) + " more unavailable · open Canary for details"
        const awaitingLimit = Math.max(0, 6 - Math.min(affected.length, affectedLimit) - Math.min(unknown.length, unknownLimit))
        for (const row of awaiting.slice(0, awaitingLimit))
            detail += "\nAwaiting confirmation: " + row.name
        if (awaiting.length > awaitingLimit)
            detail += "\n+" + (awaiting.length - awaitingLimit) + " more awaiting confirmation · open Canary for details"
        if (affectedFavourites)
            detail += "\nAffected favourites with alerts off: " + affectedFavourites
        return {level: level, detail: detail, stale: stale > 0, affectedCount: affected.length}
    }

    function feedFailureText(count) {
        if (count === 1) return "One status feed didn’t respond in the last feed check."
        if (count > 1) return count + " status feeds didn’t respond in the last feed check."
        return ""
    }

    function connectivityName(value) {
        switch (value) {
        case NetworkConnectivity.None: return "none"
        case NetworkConnectivity.Portal: return "portal"
        case NetworkConnectivity.Limited: return "limited"
        case NetworkConnectivity.Full: return "full"
        default: return "unknown"
        }
    }

    function readConnectivityCheck(code, output) {
        const match = /^u ([0-4])$/.exec(output.trim())
        return code === 0 && match ? connectivityName(Number(match[1])) : "unknown"
    }

    function failedFeedBatchAt(model) {
        if (!model.allFeedsFailed) return 0
        const batch = model.failedBatchAt ?? model.attempt ?? 0
        // A single provider failure is ambiguous unless both independent probes agree.
        const corroborated = model.probe && model.connection === "unverified"
            && model.connectionChecked === batch && ["dns", "route", "tls"].includes(model.connectionReason)
        return model.failedBatchSize >= 2 || (model.failedBatchSize === 1 && corroborated) ? batch : 0
    }

    function recheckConnectivity() {
        const now = Date.now() / 1000
        if ((!opened && !dataModel.background) || connectivity !== "full"
            || !failedFeedBatch || failedFeedBatch === recheckedBatch
            || now - failedFeedBatch > 900 || now - recheckStarted < 60 || connectivityCheck.running)
            return
        recheckedBatch = failedFeedBatch
        recheckStarted = now
        recheckResult = "checking"
        connectivityCheck.running = true
    }

    function verdictFor(model, network, now, recheck) {
        const watched = model.rows.filter(row => row.kind === "feed" && (row.alert || row.favourite))
        const current = watched.filter(row => hasCurrentStatus(row, now))
        const affected = current.filter(row => row.active)
        const notices = watched.filter(row => row.noticeOnly && row.checkSucceeded && now - row.checked <= 900)
        const unavailable = watched.length - current.length - notices.length
        let service
        if (affected.length === 1) service = affected[0].name + " reports an active incident"
        else if (affected.length > 1) service = affected.length + " services report active incidents"
        else if (!watched.length) service = "No favourite or alert-enabled status feeds"
        else if (!model.attempt && unavailable === watched.length) service = "Waiting for the first service check"
        else if (unavailable) service = "Current status unavailable for " + unavailable
            + (unavailable === 1 ? " watched service" : " watched services")
        else if (current.some(row => row.missingActive)) service = "Previous incidents await confirmation"
        else if (current.length) service = "No active incidents reported by watched status feeds"
        else service = "Public notice feeds checked"

        const checked = model.connectionChecked ?? model.attempt
        const recentProbe = model.probe && checked && now - checked <= 900
        const failedBatch = failedFeedBatchAt(model)
        if (failedBatch && model.connectionChecked === failedBatch && recentProbe
            && model.connection === "unverified" && model.failedBatchSize > 1
            && network === "full" && (!recheck || recheck === "unknown" || recheck === "full")) {
            const reason = ({dns: "Possible DNS problem", route: "Possible routing problem",
                             tls: "Secure connections failed"})[model.connectionReason]
            if (reason && recheck === "full")
                return {headline: "Network connected · " + reason.toLowerCase(),
                        detail: model.failedBatchSize + " feeds and both connection checks failed."}
            if (reason) return {headline: reason, detail: model.failedBatchSize
                + " feeds and both connection checks failed. Service status is unverified."}
        }
        if (network === "full" && failedBatch && now - failedBatch <= 900) {
            if (recheck === "checking") return {headline: service, detail: "Checking internet access"}
            if (!recheck || recheck === "unknown")
                return {headline: service, detail: "Internet reachability unverified"}
            // The method returns the new reading even if the property has not yet changed.
            network = recheck
        }
        const reachable = network === "full" || (recentProbe && model.connection === "reachable")
        const diagnosis = recentProbe && model.connection === "unverified" ? ({
            dns: "DNS lookup failed",
            route: "No network route to the check servers",
            tls: "Secure connection failed (TLS)"
        }[model.connectionReason] || "") : ""
        const failure = diagnosis ? "Last connection check · " + diagnosis : ""
        const networkDetail = failure ? failure + "\n" + service : service
        if (network === "portal") return {headline: "This network needs you to sign in", detail: service}
        if (network === "none") return {headline: "Internet connection unavailable", detail: networkDetail}
        if (network === "limited") return {headline: "Internet connectivity is limited", detail: networkDetail}

        if (reachable && affected.length) return {headline: "Internet reachable · " + service, detail: ""}
        const connection = reachable ? "Internet reachable"
            : model.probe ? failure || "Internet reachability unverified" : "Internet reachability not checked"
        return {headline: service, detail: connection}
    }

    function relativeTime(timestamp, now) {
        const minutes = Math.floor(Math.max(0, now - timestamp) / 60)
        if (minutes < 1) return "just now"
        if (minutes < 60) return minutes + " min ago"
        const hours = Math.floor(minutes / 60)
        if (hours < 24) return hours + (hours === 1 ? " hour ago" : " hours ago")
        const days = Math.floor(hours / 24)
        return days + (days === 1 ? " day ago" : " days ago")
    }

    function quietHoursEnd(now, start = 1320, finish = 480) {
        const end = new Date(now * 1000)
        const minute = 60 * end.getHours() + end.getMinutes()
        if ((minute - start + 1440) % 1440 >= (finish - start + 1440) % 1440) return 0
        if (minute >= finish) end.setDate(end.getDate() + 1)
        end.setHours(Math.floor(finish / 60), finish % 60, 0, 0)
        return end.getTime() / 1000
    }

    function clockText(minutes) {
        return String(Math.floor(minutes / 60)).padStart(2, "0") + ":" + String(minutes % 60).padStart(2, "0")
    }

    function editGroup(name) {
        originalGroup = name
        originalMembers = name ? dataModel.groups[name].slice() : []
        groupMembers = originalMembers.slice()
        groupName.text = name
        confirmDelete = false
        page = "edit-group"
    }

    function showQr(name, url) {
        detailReturn = page
        detailService = name
        qrUrl = url
        page = "qr"
        run(["qr", url])
    }

    Timer {
        interval: 15000
        repeat: true
        running: root.opened || root.dataModel.rows.some(row => row.alert || (row.favourite && row.kind === "feed"))
        onTriggered: root.nowSeconds = Date.now() / 1000
    }
    readonly property string helper: decodeURIComponent(Qt.resolvedUrl("outages.py").toString().replace(/^file:\/\//, ""))
    readonly property color ink: bar ? bar.foreground : Commons.Color.foreground

    function when(timestamp) {
        return new Date(timestamp * 1000).toLocaleString(Qt.locale(I18n.formatLocale))
    }

    function shortTime(timestamp) {
        return new Date(timestamp * 1000).toLocaleTimeString(Qt.locale(I18n.formatLocale), Locale.ShortFormat)
    }

    function maintenanceTime(start, end) {
        const locale = Qt.locale(I18n.formatLocale)
        const firstDay = new Date(start * 1000).toLocaleDateString(locale, Locale.ShortFormat)
        const lastDay = new Date(end * 1000).toLocaleDateString(locale, Locale.ShortFormat)
        return firstDay + " · " + shortTime(start) + " – "
            + (firstDay === lastDay ? "" : lastDay + " · ") + shortTime(end)
    }

    function open() {
        page = "favourites"
        nowSeconds = Date.now() / 1000
        errorMessage = ""
        testAlertSent = false
        controller.show()
        run(["open"])
    }
    function close() { controller.hide() }
    function searchText(value) {
        return value.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    }
    function goBack() {
        if (page === "history" || page === "qr" || page === "pause-feed") page = detailReturn
        else if (page === "new-target") page = "monitors"
        else if (page === "transfer") page = "settings"
        else if (page === "edit-group") page = "groups"
        else if (pickingComponents) {
            page = componentReturnPage
            componentServiceId = ""
        } else if (confirmingRemoval) {
            page = removalReturnPage
            removingServiceId = ""
        } else if (pickingCountry || addingCustom) {
            page = "directory"
        } else if (page !== "favourites") {
            page = "favourites"
        } else {
            query = ""
            serviceCategory = ""
            serviceKind = ""
            page = "directory"
        }
        errorMessage = ""
    }
    function openComponents(row) {
        componentReturnPage = page
        componentServiceId = row.id
        componentQuery = ""
        componentChoices = null
        selectedComponents = row.alertComponents.slice()
        page = "components"
        run(["components", row.id])
    }
    function run(args) {
        const checking = ["refresh", "open", "visit", "poll", "reconnect", "refresh-one"].includes(args[0])
        const process = checking ? refreshWorker : worker
        if (process.running) {
            if (args[0] === "open") openPending = true
            return
        }
        errorMessage = ""
        if (!checking) feedback = ""
        process.command = ["python3", helper].concat(args)
        process.running = true
    }
    Component.onCompleted: run(["poll", pollNetwork])

    component Copy: Text {
        textFormat: Text.PlainText
        color: root.ink
        font.family: root.bar ? root.bar.fontFamily : Style.font.family
        font.pixelSize: Style.font.body
        wrapMode: Text.Wrap
    }
    component CheckTime: Copy {
        id: checkTime
        required property string prefix
        property real timestamp: 0
        visible: timestamp > 0
        font.pixelSize: Style.font.caption
        text: visible ? prefix + " " + root.relativeTime(timestamp, root.nowSeconds) : ""
        Accessible.description: visible ? root.when(timestamp) : ""
        HoverHandler { id: timeHover }
        PanelToolTip {
            visible: checkTime.visible && timeHover.hovered
            text: checkTime.visible ? root.when(checkTime.timestamp) : ""
        }
    }
    component Action: Controls.Button {
        id: action
        font.family: root.bar ? root.bar.fontFamily : Style.font.family
        font.pixelSize: Style.font.body
        contentItem: Copy {
            text: action.text
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            opacity: action.enabled ? 1 : 0.55
        }
        background: Rectangle {
            radius: Style.space(5)
            color: action.down ? Qt.alpha(root.ink, .20) : Qt.alpha(root.ink, action.hovered ? .13 : .06)
            border.color: Qt.alpha(root.ink, action.activeFocus ? .7 : .18)
        }
    }
    component Field: Controls.TextField {
        id: field
        Layout.fillWidth: true
        font.family: root.bar ? root.bar.fontFamily : Style.font.family
        font.pixelSize: Style.font.body
        color: root.ink
        placeholderTextColor: Qt.alpha(root.ink, 0.65)
        background: Rectangle {
            radius: Style.space(5)
            color: Qt.alpha(root.ink, 0.06)
            border.color: Qt.alpha(root.ink, field.activeFocus ? 0.7 : 0.18)
        }
    }
    component SettingSwitch: Toggle {
        id: setting
        required property string preference
        Layout.fillWidth: true
        foreground: root.ink
        fontFamily: root.bar ? root.bar.fontFamily : Style.font.family
        checked: !!root.dataModel[preference]
        enabled: !worker.running
        opacity: enabled ? 1 : 0.6
        Accessible.role: Accessible.CheckBox
        Accessible.name: label
        Accessible.description: description
        Accessible.checkable: true
        Accessible.checked: checked
        Accessible.onPressAction: if (setting.enabled) setting.clicked()
        onClicked: {
            if (!enabled) return
            const args = [preference, String(!checked)]
            if (preference === "background") args.push(root.pollNetwork)
            root.run(args)
        }
    }
    component ExternalAction: Action {
        id: link
        required property string destination
        required property string destinationUrl
        property string serviceName: ""
        text: destination + " ↗"
        Accessible.role: Accessible.Link
        Accessible.name: link.destination + (link.serviceName ? " for " + link.serviceName : "")
        Accessible.description: "Opens in browser"
        Accessible.onPressAction: if (link.enabled) link.clicked()
        enabled: !!destinationUrl
        onClicked: Qt.openUrlExternally(destinationUrl)
    }
    component CountryChoice: Action {
        id: choice
        required property string code
        readonly property bool selected: root.dataModel.country === code
        text: root.dataModel.countries?.[code] || ""
        Accessible.name: text + (selected ? ", selected" : "")
        enabled: !worker.running
        contentItem: Copy {
            text: choice.text + (choice.selected ? "  ✓" : "")
            font.bold: choice.selected
            verticalAlignment: Text.AlignVCenter
        }
        onClicked: root.run(["country", code])
    }
    component CanaryWorker: Process {
        id: process
        environment: ({PYTHONDONTWRITEBYTECODE: "1"})
        stdout: StdioCollector { id: output; waitForEnd: true }
        stderr: StdioCollector { id: diagnostics; waitForEnd: true }
        onExited: function(code) {
            const operation = process.command[2]
            if (process === healthWorker && root.observationPending)
                Qt.callLater(root.observeConnection)
            if (process === refreshWorker && root.openPending) {
                root.openPending = false
                if (root.opened) Qt.callLater(() => root.run(["open"]))
            }
            if (diagnostics.text.trim()) console.warn(diagnostics.text.trim())
            try {
                if (code !== 0) throw new Error("failed")
                const result = JSON.parse(output.text)
                if (operation === "check-update") {
                    root.updateResult = result
                    return
                }
                if (operation === "test-alert") {
                    if (!result.testAlertSent) throw new Error("notification failed")
                    root.testAlertSent = true
                    return
                }
                if (operation === "components") {
                    if (root.pickingComponents && result.componentService === root.componentServiceId)
                        root.componentChoices = result.components
                    return
                }
                if (result.inputError) {
                    root.errorMessage = result.inputError
                    return
                }
                if (result.copied || result.reportPath) {
                    root.feedback = result.copied ? "Incident details copied." : "Saved " + result.reportPath
                    return
                }
                if (operation === "qr") {
                    if (root.page === "qr") root.qrSource = result.qr
                    return
                }
                if (operation === "history") {
                    if (root.page === "history") root.timeline = result.history
                    return
                }
                if (operation === "discover") {
                    if (root.addingCustom && serviceUrl.text === process.command[3]) {
                        root.candidate = result.candidate
                        root.candidateName = result.candidateName
                    }
                    return
                }
                if (operation === "preview-import") {
                    if (root.page === "transfer") root.importPreview = result.preview
                    return
                }
                if (operation === "export") {
                    root.exportedPath = result.exported
                    importPath.text = result.exported
                    return
                }
                if (operation === "group" && root.page === "edit-group") root.page = "groups"
                if (operation === "schedule") root.feedback = "Quiet hours saved."
                if (operation === "import") {
                    root.importPreview = null
                    root.feedback = "Settings imported."
                    startTime.text = Qt.binding(() => root.clockText(root.dataModel.quietStart ?? 1320))
                    endTime.text = Qt.binding(() => root.clockText(root.dataModel.quietEnd ?? 480))
                }
                root.nowSeconds = Date.now() / 1000
                if ((result.revision || 0) >= (root.dataModel.revision || 0))
                    root.dataModel = result
                if (operation === "poll" && !root.firstTargetPoll) {
                    root.firstTargetPoll = true
                    if (result.background && result.targets?.length) root.checkTargets("monitor-poll")
                }
                if (operation === "add-target") {
                    if (root.page === "new-target") root.page = "monitors"
                    root.checkTargets("check-target", result.addedTarget)
                }
                if (operation === "snooze-service" && root.page === "pause-feed") root.goBack()
                if (operation === "refresh-one") {
                    const row = result.rows.find(r => r.id === process.command[3])
                    root.feedback = row?.checkSucceeded ? "Checked " + row.name : "Service check failed."
                }
                if (operation === "country" && root.pickingCountry) {
                    if (!(root.dataModel.categories || []).includes(root.serviceCategory))
                        root.serviceCategory = ""
                    root.page = "directory"
                }
                if (result.added && root.addingCustom)
                    root.addedServiceId = result.added
                if (operation === "remove-custom" && root.confirmingRemoval)
                    root.goBack()
                if (operation === "alert-components" && root.pickingComponents)
                    root.goBack()
                if (root.opened && !root.dataModel.attempt && operation === "poll")
                    Qt.callLater(() => root.run(["visit"]))
            } catch (_) {
                if (operation === "check-update") {
                    root.updateResult = {updateError: true}
                    return
                }
                root.errorMessage = operation === "add-custom" ? "Could not save the service. Try again."
                    : operation === "remove-custom" ? "Could not remove the service. Try again."
                    : operation === "country" ? "Could not save the country. Try again."
                    : operation === "test-alert" ? "Could not send the test alert. Try again."
                    : operation === "components" ? "Could not load the component list. Try again."
                    : process === refreshWorker ? "Could not complete the check. Try Check now."
                    : "Could not save the change. Try again."
            }
        }
    }
    Process {
        id: networkSettings
        command: ["omarchy-shell", "omarchy.network", "open"]
    }
    CanaryWorker { id: worker }
    CanaryWorker { id: refreshWorker }
    CanaryWorker { id: healthWorker }
    CanaryWorker { id: targetWorker }
    Timer {
        interval: 300000
        repeat: true
        running: root.watching
        onTriggered: root.observeConnection()
    }
    Timer {
        interval: 300000
        repeat: true
        running: !!root.dataModel.background && !!root.dataModel.targets?.length
        onTriggered: root.checkTargets("monitor-poll")
    }
    Process {
        id: connectivityCheck
        command: ["busctl", "--system", "--timeout=8s", "--allow-interactive-authorization=no",
                  "call", "org.freedesktop.NetworkManager", "/org/freedesktop/NetworkManager",
                  "org.freedesktop.NetworkManager", "CheckConnectivity"]
        stdout: StdioCollector { id: connectivityOutput; waitForEnd: true }
        onExited: function(code) {
            if (root.recheckResult === "checking")
                root.recheckResult = root.readConnectivityCheck(code, connectivityOutput.text)
        }
    }
    Timer {
        id: reconnectTimer
        interval: 6000
        onTriggered: {
            if (!root.dataModel.background || root.connectivity !== "full") return
            if (refreshWorker.running || worker.running) restart()
            else root.run(["reconnect"])
        }
    }
    Timer {
        interval: 300000
        repeat: true
        running: !!root.dataModel.background
        onTriggered: root.run(["poll", root.pollNetwork])
    }
    Timer {
        interval: 60000
        repeat: true
        running: root.opened && !root.dataModel.background
        onTriggered: root.run(["visit"])
    }
    IpcHandler {
        target: "shaggyrs6.service-outages"
        function status(): string { return JSON.stringify(root.dataModel) }
        function connectionStatus(): string {
            return JSON.stringify({connectivity: root.connectivity, verdict: root.verdict,
                                   opened: root.opened, reconnectPending: reconnectTimer.running})
        }
        function indicatorStatus(): string { return JSON.stringify(root.indicator) }
        function previewColours(): void { root.previewColours() }
        function stopPreview(): void { previewTimer.stop() }
        function show(): void { root.open() }
        function hide(): void { root.close() }
    }
    KeyboardPanel {
        id: popup
        anchorItem: root.anchorItem
        owner: root.ownerWidget || root
        bar: root.bar
        open: root.opened
        focusTarget: content
        contentWidth: popup.fittedContentWidth(Style.space(540))
        contentHeight: popup.fittedContentHeight(Style.space(620))

        FocusScope {
            id: content
            anchors.fill: parent
            Keys.onEscapePressed: root.close()

            ColumnLayout {
                anchors.fill: parent
                spacing: Style.space(10)
                RowLayout {
                    Layout.fillWidth: true
                    Copy {
                        Layout.fillWidth: true
                        text: root.showingStatusKey ? "Bird status key" : "Omarchy Canary"
                        font.pixelSize: Style.font.subtitle
                        font.bold: true
                    }
                    Action {
                        visible: root.page === "favourites" || root.directory || root.settings
                        text: refreshWorker.running ? "Checking…" : "Check now"
                        enabled: !refreshWorker.running
                        onClicked: root.run(["refresh"])
                    }
                    Action {
                        text: root.page === "favourites" ? "Add a service" : "Back"
                        enabled: !worker.running || !["add-custom", "remove-custom", "alert-components"].includes(worker.command[2])
                        onClicked: root.goBack()
                    }
                    Action {
                        visible: root.page === "favourites"
                        text: "Settings"
                        onClicked: {
                            root.testAlertSent = false
                            root.page = "settings"
                        }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true
                    visible: root.page === "favourites"
                    implicitHeight: verdictContent.implicitHeight + Style.space(20)
                    radius: Style.space(6)
                    color: Qt.alpha(root.ink, .08)
                    ColumnLayout {
                        id: verdictContent
                        anchors.fill: parent
                        anchors.margins: Style.space(10)
                        spacing: Style.space(3)
                        Copy {
                            Layout.fillWidth: true
                            text: root.verdict.headline
                            font.pixelSize: Style.font.subtitle
                            font.bold: true
                        }
                        Copy {
                            Layout.fillWidth: true
                            visible: !!text
                            text: root.verdict.detail
                            font.pixelSize: Style.font.caption
                        }
                        Copy {
                            Layout.fillWidth: true
                            visible: !!text
                            text: {
                                const groups = root.dataModel.groups || {}
                                const names = Object.keys(groups).filter(name =>
                                    root.affectedServices.some(row => groups[name].includes(row.id)))
                                return names.length ? "May affect · " + names.join(", ") : ""
                            }
                            maximumLineCount: 2
                            elide: Text.ElideRight
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.connectivity === "none" && !!root.dataModel.regionalOutageLinks?.length
                            Layout.topMargin: Style.space(5)
                            spacing: Style.space(5)

                            Copy {
                                Layout.fillWidth: true
                                text: "Regional outage reports · "
                                    + (root.dataModel.country === "global" ? "Worldwide" : root.countryLabel)
                                font.bold: true
                            }
                            Flow {
                                Layout.fillWidth: true
                                spacing: Style.space(5)
                                Repeater {
                                    model: root.connectivity === "none" ? root.dataModel.regionalOutageLinks || [] : []
                                    delegate: ExternalAction {
                                        required property var modelData
                                        destination: modelData.name
                                        destinationUrl: modelData.url
                                        serviceName: root.dataModel.country === "global" ? "" : root.countryLabel
                                    }
                                }
                            }
                            Flow {
                                Layout.fillWidth: true
                                spacing: Style.space(5)
                                Action {
                                    text: "Scan report on phone"
                                    enabled: !worker.running
                                    onClicked: root.showQr("Cloudflare Radar", root.dataModel.regionalOutageLinks[0].url)
                                }
                                Action {
                                    text: "Network settings"
                                    onClicked: {
                                        root.close()
                                        networkSettings.running = true
                                    }
                                }
                            }
                            Copy {
                                Layout.fillWidth: true
                                text: "If these pages won’t open here, check from a phone using mobile data."
                                font.pixelSize: Style.font.caption
                            }
                        }
                    }
                }
                Copy {
                    Layout.fillWidth: true
                    visible: !!text && !root.showingStatusKey
                    text: root.errorMessage || root.feedback
                    font.pixelSize: Style.font.caption
                }
                Copy {
                    Layout.fillWidth: true
                    visible: root.page === "favourites" && !!text
                    text: root.feedFailureText(root.dataModel.failedBatchSize)
                    font.pixelSize: Style.font.caption
                }
                RowLayout {
                    Layout.fillWidth: true
                    visible: root.page === "favourites" && !!root.alertMuteText
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: Style.space(2)
                        Copy {
                            Layout.fillWidth: true
                            text: root.alertMuteText
                            font.bold: true
                            font.pixelSize: Style.font.caption
                        }
                        Copy {
                            Layout.fillWidth: true
                            visible: root.alertsPaused && root.quietUntil > 0
                            text: visible ? "Quiet hours still apply until " + root.shortTime(root.quietUntil) : ""
                            font.pixelSize: Style.font.caption
                        }
                    }
                    Action {
                        visible: root.alertsPaused
                        enabled: !worker.running
                        text: "Resume"
                        Accessible.name: "Resume paused Canary alerts"
                        onClicked: root.run(["snooze", "false"])
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    visible: root.pickingCountry
                    spacing: Style.space(8)

                    Copy { text: "Choose provider country"; font.bold: true }
                    Field {
                        id: countrySearch
                        placeholderText: "Search by country name or code"
                        Accessible.name: "Search countries"
                        text: root.countryQuery
                        onTextEdited: {
                            root.countryQuery = text
                            countryResults.positionViewAtBeginning()
                        }
                        onAccepted: {
                            if (!worker.running && root.matchingCountries.length === 1)
                                root.run(["country", root.matchingCountries[0]])
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        visible: !root.searchingCountries
                        Action {
                            text: root.browseCountries ? "Show local coverage" : "Browse all countries"
                            onClicked: {
                                root.browseCountries = !root.browseCountries
                                countryResults.positionViewAtBeginning()
                            }
                        }
                        CountryChoice { code: "global" }
                    }
                    Copy {
                        Layout.fillWidth: true
                        visible: !root.searchingCountries
                        text: root.browseCountries ? "All countries" : "Countries with local providers"
                        font.pixelSize: Style.font.caption
                    }
                    Copy {
                        visible: root.searchingCountries && !root.matchingCountries.length
                        text: "No matching countries"
                    }
                    ListView {
                        id: countryResults
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        visible: count > 0
                        clip: true
                        model: root.matchingCountries
                        boundsBehavior: Flickable.StopAtBounds
                        Controls.ScrollBar.vertical: Controls.ScrollBar { id: countryScrollbar }
                        delegate: CountryChoice {
                            required property string modelData
                            code: modelData
                            width: countryResults.width - countryScrollbar.width
                        }
                    }
                    Item { Layout.fillHeight: true; visible: !countryResults.visible }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    visible: root.pickingComponents
                    spacing: Style.space(8)

                    Copy {
                        Layout.fillWidth: true
                        text: "Alert components · " + (root.componentService?.name || "")
                        font.bold: true
                    }
                    Copy {
                        Layout.fillWidth: true
                        text: root.componentService?.noComponentLabels
                                    ? "Recent incidents have no component labels. You’ll still get every unlabelled alert, even with a filter."
                                    : "Choose which components can send notifications. Incidents with no listed components still send alerts. The panel still shows all incidents."
                    }
                    Copy {
                        Layout.fillWidth: true
                        visible: !!root.componentService && !root.componentService.alert
                        text: "Alerts are off for this service. Enable alerts on its card to use this filter."
                    }
                    Copy {
                        Layout.fillWidth: true
                        visible: !root.componentChoices?.length
                        text: worker.running && worker.command[2] === "components" ? "Loading components…"
                            : root.componentChoices ? "This provider lists no components."
                            : "Could not load the component list."
                    }
                    Action {
                        visible: !root.componentChoices && !worker.running
                        text: "Retry"
                        onClicked: root.run(["components", root.componentServiceId])
                    }
                    Field {
                        visible: !!root.componentChoices?.length
                        placeholderText: "Search components"
                        Accessible.name: "Search components"
                        text: root.componentQuery
                        onTextEdited: {
                            root.componentQuery = text
                            componentList.positionViewAtBeginning()
                        }
                    }
                    ListView {
                        id: componentList
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        visible: count > 0
                        clip: true
                        model: root.pickingComponents ? (root.componentChoices || []).filter(
                            component => root.searchText(component.name).includes(root.searchText(root.componentQuery.trim()))) : []
                        boundsBehavior: Flickable.StopAtBounds
                        Controls.ScrollBar.vertical: Controls.ScrollBar {}
                        delegate: Toggle {
                            required property var modelData
                            width: componentList.width - Style.space(12)
                            label: modelData.name
                            foreground: root.ink
                            fontFamily: root.bar ? root.bar.fontFamily : Style.font.family
                            enabled: !worker.running
                            checked: root.selectedComponents.includes(modelData.id)
                            Accessible.role: Accessible.CheckBox
                            Accessible.name: label
                            Accessible.checkable: true
                            Accessible.checked: checked
                            Accessible.onPressAction: if (enabled) clicked()
                            onClicked: root.selectedComponents = checked
                                ? root.selectedComponents.filter(key => key !== modelData.id)
                                : root.selectedComponents.concat(modelData.id)
                        }
                    }
                    Copy {
                        visible: !!root.componentChoices?.length && componentList.count === 0
                        text: "No matching components."
                    }
                    Item { Layout.fillHeight: true; visible: !componentList.visible }
                    RowLayout {
                        Layout.fillWidth: true
                        Copy {
                            Layout.fillWidth: true
                            text: root.selectedComponents.length ? root.selectedComponents.length + " selected"
                                : "All components"
                        }
                        Action {
                            visible: root.selectedComponents.length > 0
                            enabled: !worker.running
                            text: "Use all components"
                            onClicked: root.selectedComponents = []
                        }
                        Action {
                            text: "Save alert filter"
                            enabled: !worker.running && !!root.componentService
                            onClicked: root.run(["alert-components", root.componentServiceId].concat(root.selectedComponents))
                        }
                    }
                }

                Controls.ScrollView {
                    id: mainScroll
                    visible: !root.pickingCountry && !root.pickingComponents
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    contentWidth: availableWidth
                    clip: true
                    ColumnLayout {
                        width: parent.width
                        spacing: Style.space(8)
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.page === "pause-feed"
                            Copy { Layout.fillWidth: true; font.bold: true; text: "Pause alerts · " + root.detailService }
                            Copy { Layout.fillWidth: true; text: "Service checks continue. Other subscriptions keep their own alert settings." }
                            Flow {
                                Layout.fillWidth: true
                                spacing: Style.space(6)
                                Repeater {
                                    model: [15, 60, 240]
                                    delegate: Action {
                                        required property int modelData
                                        text: modelData === 15 ? "15 minutes" : modelData === 60 ? "1 hour" : "4 hours"
                                        enabled: !worker.running
                                        onClicked: root.run(["snooze-service", root.pauseId, String(modelData)])
                                    }
                                }
                                Action {
                                    text: "Resume now"
                                    enabled: !worker.running
                                    onClicked: root.run(["snooze-service", root.pauseId, "0"])
                                }
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.page === "health"
                            Copy { text: "Internet health"; font.bold: true; font.pixelSize: Style.font.subtitle }
                            SettingSwitch {
                                preference: "recordHealth"
                                label: "Record connection history"
                                description: "Keep up to 30 days on this PC. Gaps and sleep are excluded."
                            }
                            SettingSwitch {
                                preference: "connectionAlerts"
                                visible: !!root.dataModel.recordHealth
                                label: "Connection and recovery alerts"
                                description: "Notify me when connectivity drops or returns. Quiet hours and pauses apply."
                            }
                            Copy {
                                Layout.fillWidth: true
                                visible: !root.dataModel.background
                                text: "Enable Background checks in Settings for monitoring while the panel is closed."
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                Repeater {
                                    model: [7, 30]
                                    delegate: Action {
                                        required property int modelData
                                        checked: root.healthDays === modelData
                                        text: (checked ? "✓ " : "") + modelData + " days"
                                        onClicked: root.healthDays = modelData
                                    }
                                }
                                Item { Layout.fillWidth: true }
                                Action {
                                    text: "Export CSV"
                                    enabled: !worker.running && root.summary.observed > 0
                                    onClicked: root.run(["health-export", String(root.healthDays), reportFolder.text])
                                }
                            }
                            Field {
                                id: reportFolder
                                text: "~/Downloads"
                                Accessible.name: "CSV export folder"
                            }
                            Copy {
                                Layout.fillWidth: true
                                font.bold: true
                                text: root.summary.observed > 0 ? root.summary.count + (root.summary.count === 1 ? " interruption · " : " interruptions · ")
                                    + root.duration(root.summary.interrupted) + " affected"
                                    : "Waiting for connection observations"
                            }
                            Copy {
                                Layout.fillWidth: true
                                visible: root.summary.observed > 0
                                text: "Observed " + root.duration(root.summary.observed) + " · Longest interruption "
                                    + root.duration(root.summary.longest)
                            }
                            Copy {
                                Layout.fillWidth: true
                                font.pixelSize: Style.font.caption
                                text: "Estimated from this PC. Limited access and sign-in pages count as interruptions. Unknown periods are excluded."
                            }
                            Repeater {
                                model: root.page === "health" ? (root.summary.rows || []).slice(0, 30) : []
                                delegate: ColumnLayout {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    Copy { text: modelData.reason + " · " + root.duration(modelData.duration); font.bold: true }
                                    Copy { Layout.fillWidth: true; text: root.maintenanceTime(modelData.start, modelData.end) }
                                }
                            }
                            Copy { visible: (root.summary.rows || []).length > 30; text: "Export the CSV for all observations." }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.page === "monitors"
                            Copy { text: "Personal monitors"; font.bold: true; font.pixelSize: Style.font.subtitle }
                            Copy {
                                Layout.fillWidth: true
                                text: root.dataModel.background
                                    ? "Checked every five minutes on this PC. Alerts require two failed checks after a successful baseline."
                                    : "Use Check now, or enable Background checks in Settings for automatic checks."
                            }
                            RowLayout {
                                Action { text: "Add a website"; onClicked: root.startTarget("website") }
                                Action { text: "Add a device"; onClicked: root.startTarget("device") }
                                Action {
                                    text: targetWorker.running ? "Checking…" : "Check now"
                                    enabled: !targetWorker.running && !!root.dataModel.targets?.length
                                    onClicked: root.checkTargets("check-targets")
                                }
                            }
                            Repeater {
                                model: root.page === "monitors" ? root.dataModel.targets || [] : []
                                delegate: ColumnLayout {
                                    id: targetCard
                                    required property var modelData
                                    Layout.fillWidth: true
                                    Layout.topMargin: Style.space(8)
                                    Copy { Layout.fillWidth: true; font.bold: true; text: targetCard.modelData.name }
                                    Copy { Layout.fillWidth: true; text: targetCard.modelData.address; wrapMode: Text.WrapAnywhere }
                                    Copy {
                                        Layout.fillWidth: true
                                        text: (targetCard.modelData.result || "Awaiting first check")
                                            + (targetCard.modelData.checked ? " · " + root.relativeTime(targetCard.modelData.checked, root.nowSeconds) : "")
                                    }
                                    RowLayout {
                                        Action {
                                            text: "Check"
                                            enabled: !targetWorker.running
                                            onClicked: root.checkTargets("check-target", targetCard.modelData.id)
                                        }
                                        Action {
                                            text: targetCard.modelData.alert ? "Disable alerts" : "Enable alerts"
                                            enabled: !worker.running
                                            onClicked: root.run(["target-alert", targetCard.modelData.id, String(!targetCard.modelData.alert)])
                                        }
                                        Action {
                                            text: root.removeTarget === targetCard.modelData.id ? "Confirm remove" : "Remove"
                                            enabled: !worker.running
                                            onClicked: {
                                                if (root.removeTarget === targetCard.modelData.id)
                                                    root.run(["remove-target", root.removeTarget])
                                                else root.removeTarget = targetCard.modelData.id
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.page === "new-target"
                            Copy { font.bold: true; text: root.deviceMode ? "Monitor a local device" : "Monitor a website" }
                            Copy {
                                Layout.fillWidth: true
                                text: root.deviceMode
                                    ? "Enter a private IPv4 address. Devices can block ping. This address is checked on any network you join."
                                    : "Enter a public HTTPS page. Canary checks the response without following redirects. Use the final address without a query or fragment."
                            }
                            Field { id: targetName; maximumLength: 60; placeholderText: "Name"; Accessible.name: "Monitor name" }
                            Field {
                                id: targetAddress
                                maximumLength: 2048
                                placeholderText: root.deviceMode ? "192.168.1.20" : "https://example.org/"
                                Accessible.name: root.deviceMode ? "Private IPv4 address" : "Public website address"
                            }
                            Copy { Layout.fillWidth: true; text: "Saved on this PC only. Alerts start disabled." }
                            Action {
                                text: "Save and check"
                                enabled: !worker.running && !targetWorker.running && !!targetName.text.trim() && !!targetAddress.text.trim()
                                onClicked: root.run(["add-target", root.deviceMode ? "device" : "website", targetName.text, targetAddress.text])
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.page === "transfer"
                            Copy { text: "Portable settings"; font.bold: true }
                            Copy {
                                Layout.fillWidth: true
                                text: "Save your choices and custom addresses as a private JSON file. Incident history stays here."
                            }
                            Field {
                                id: exportFolder
                                text: "~/Downloads"
                                Accessible.name: "Export folder"
                            }
                            Action {
                                text: "Export settings"
                                enabled: !worker.running
                                onClicked: root.run(["export", exportFolder.text])
                            }
                            Copy {
                                Layout.fillWidth: true
                                visible: !!root.exportedPath
                                text: "Saved to " + root.exportedPath
                                wrapMode: Text.WrapAnywhere
                            }
                            Field {
                                id: importPath
                                placeholderText: "Paste the path to a Canary JSON file"
                                Accessible.name: "Settings file path"
                                enabled: !worker.running
                                onTextChanged: root.importPreview = null
                            }
                            Action {
                                text: "Preview import"
                                enabled: !worker.running && !!importPath.text.trim()
                                onClicked: root.run(["preview-import", importPath.text.trim()])
                            }
                            Copy {
                                Layout.fillWidth: true
                                visible: !!root.importPreview
                                wrapMode: Text.WrapAnywhere
                                text: {
                                    const p = root.importPreview
                                    if (!p) return ""
                                    return p.country + " · " + p.favourites + " favourites · " + p.alerts + " subscriptions"
                                        + "\nBackground checks " + (p.background ? "on" : "off")
                                        + " · Extra check " + (p.probe ? "on" : "off")
                                        + "\nThis replaces your preferences, groups and alert choices. Existing custom services are retained."
                                        + (p.custom.length ? "\nImported addresses\n" + p.custom.join("\n") : "")
                                }
                            }
                            Action {
                                visible: !!root.importPreview
                                enabled: !worker.running
                                text: "Apply imported settings"
                                onClicked: root.run(["import", importPath.text.trim(), root.importPreview.checksum])
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.page === "groups"
                            Copy { text: "Impact groups"; font.bold: true }
                            Copy {
                                Layout.fillWidth: true
                                text: "Group services by activity, such as Trading or Home. Alerts follow your subscriptions. Manual links stay available here."
                            }
                            Action { text: "New group"; onClicked: root.editGroup("") }
                            Flow {
                                Layout.fillWidth: true
                                spacing: Style.space(5)
                                Repeater {
                                    model: root.page === "groups" ? root.suggestions : []
                                    delegate: Action {
                                        required property var modelData
                                        text: "Try " + modelData.name + " (" + modelData.members.length + ")"
                                        onClicked: {
                                            const preset = modelData
                                            root.editGroup("")
                                            groupName.text = preset.name
                                            root.groupMembers = preset.members.slice()
                                        }
                                    }
                                }
                            }
                            Repeater {
                                model: root.page === "groups" ? Object.keys(root.dataModel.groups || {}) : []
                                delegate: ColumnLayout {
                                    id: groupCard
                                    required property string modelData
                                    Layout.fillWidth: true
                                    RowLayout {
                                        Copy { Layout.fillWidth: true; font.bold: true; text: groupCard.modelData }
                                        Action { text: "Edit"; onClicked: root.editGroup(groupCard.modelData) }
                                    }
                                    Repeater {
                                        model: root.dataModel.rows.filter(r => ((root.dataModel.groups || {})[groupCard.modelData] || []).includes(r.id))
                                        delegate: RowLayout {
                                            id: member
                                            required property var modelData
                                            Layout.fillWidth: true
                                            Copy {
                                                Layout.fillWidth: true
                                                text: member.modelData.name + " · " + (member.modelData.kind === "link" ? "Manual link"
                                                    : root.incidentCardStatus(member.modelData, root.nowSeconds,
                                                        member.modelData.cachedActive && !root.hasCurrentStatus(member.modelData, root.nowSeconds)))
                                            }
                                            ExternalAction {
                                                destination: root.serviceLinkLabel(member.modelData)
                                                destinationUrl: member.modelData.url
                                                serviceName: member.modelData.name
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.page === "edit-group"
                            Field {
                                id: groupName
                                maximumLength: 40
                                placeholderText: "Group name"
                                Accessible.name: "Group name"
                            }
                            RowLayout {
                                Action {
                                    text: "Save group"
                                    enabled: !worker.running && !!groupName.text.trim() && root.groupMembers.length > 0
                                    onClicked: root.run(["group", root.originalGroup, groupName.text.trim()].concat(root.groupMembers))
                                }
                                Action {
                                    visible: !!root.originalGroup
                                    enabled: !worker.running
                                    text: root.confirmDelete ? "Confirm delete" : "Delete group"
                                    onClicked: {
                                        if (root.confirmDelete) root.run(["group", root.originalGroup, ""])
                                        else root.confirmDelete = true
                                    }
                                }
                            }
                            Copy {
                                Layout.fillWidth: true
                                text: "Choose favourites or subscribed services. A service can belong to several groups."
                            }
                            Repeater {
                                model: root.page === "edit-group" ? root.dataModel.rows.filter(r =>
                                    r.favourite || r.alert || root.originalMembers.includes(r.id)) : []
                                delegate: Action {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    checked: root.groupMembers.includes(modelData.id)
                                    Accessible.checkable: true
                                    Accessible.checked: checked
                                    text: (checked ? "✓ " : "") + modelData.name
                                    onClicked: root.groupMembers = checked ? root.groupMembers.filter(id => id !== modelData.id)
                                        : root.groupMembers.concat([modelData.id])
                                }
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.page === "history"
                            Copy { Layout.fillWidth: true; font.bold: true; text: root.detailService + " · Last 30 days" }
                            Copy {
                                visible: !root.timeline.length
                                text: worker.running ? "Reading history…" : "No dated incidents in the local cache."
                            }
                            Repeater {
                                model: root.timeline
                                delegate: ColumnLayout {
                                    id: entry
                                    required property var modelData
                                    Layout.fillWidth: true
                                    Copy { Layout.fillWidth: true; font.bold: true; text: entry.modelData.title }
                                    Copy {
                                        Layout.fillWidth: true
                                        text: {
                                            const e = entry.modelData
                                            let lines = [e.status === "unlisted" ? "No longer listed by provider" : e.status]
                                            if (e.start) lines.push("Provider start · " + root.when(e.start))
                                            if (e.seen) lines.push("First seen · " + root.when(e.seen))
                                            if (e.end) lines.push((e.providerEnd ? "Resolved · " : "Recovery seen · ") + root.when(e.end))
                                            if (e.start && e.providerEnd && e.end >= e.start)
                                                lines.push("Duration · " + Math.ceil((e.end - e.start) / 60) + " min")
                                            if (e.scope.length) lines.push(e.scope.join(", "))
                                            if (e.connection) lines.push("Connection at first check · " + e.connection)
                                            return lines.join("\n")
                                        }
                                    }
                                }
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.page === "qr"
                            Copy { Layout.fillWidth: true; font.bold: true; text: root.detailService }
                            Copy { Layout.fillWidth: true; text: "Scan with your phone using mobile data." }
                            Image {
                                Layout.alignment: Qt.AlignHCenter
                                Layout.preferredWidth: Style.space(228)
                                Layout.preferredHeight: Style.space(228)
                                fillMode: Image.PreserveAspectFit
                                smooth: false
                                source: root.qrSource
                            }
                            Copy { Layout.fillWidth: true; wrapMode: Text.WrapAnywhere; text: root.qrUrl }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.showingStatusKey
                            spacing: Style.space(12)
                            Repeater {
                                model: root.showingStatusKey ? [
                                    {level: "neutral", title: "Outline · no outage verdict",
                                     help: "No services are selected for alerts, or only public notice feeds were checked."},
                                    {level: "green", title: "Solid green · no active incidents reported",
                                     help: "The selected status feeds were checked recently."},
                                    {level: "amber", affectedCount: 1, title: "1 or ! · one service affected",
                                     help: "One alert-enabled service is reporting an active incident."},
                                    {level: "red", affectedCount: 3, title: "Count or !! · multiple services affected",
                                     help: "Two or more alert-enabled services are reporting active incidents."},
                                    {level: "unknown", title: "? · status unavailable",
                                     help: "At least one selected feed could not be checked or its status is stale."},
                                    {level: "neutral", stale: true, title: "Hollow ring · awaiting confirmation",
                                     help: "There is a cached incident Canary cannot currently confirm. A ring can also appear beside a badge."}
                                ] : []
                                delegate: RowLayout {
                                    id: keyRow
                                    required property var modelData
                                    Layout.fillWidth: true
                                    spacing: Style.space(12)
                                    CanaryMark {
                                        Layout.preferredWidth: Style.space(24)
                                        Layout.preferredHeight: Style.space(24)
                                        indicator: keyRow.modelData
                                        foreground: root.ink
                                        surfaceColor: Commons.Color.popups.background
                                        baseColor: Commons.Color.background
                                    }
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        spacing: Style.space(2)
                                        Copy { Layout.fillWidth: true; text: keyRow.modelData.title; font.bold: true }
                                        Copy { Layout.fillWidth: true; text: keyRow.modelData.help; font.pixelSize: Style.font.caption }
                                    }
                                }
                            }
                            Copy {
                                Layout.fillWidth: true
                                text: "Hover over the bird for the exact count and service names."
                                font.pixelSize: Style.font.caption
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            visible: root.backgroundNeeded && (root.page === "favourites" || root.directory)
                            Copy {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: "Alerts need background checks when the panel is closed."
                                font.pixelSize: Style.font.caption
                            }
                            Action {
                                text: "Turn on background checks"
                                enabled: !worker.running
                                onClicked: root.run(["background", "true", root.pollNetwork])
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.settings
                            RowLayout {
                                Action { text: "Internet health"; onClicked: root.page = "health" }
                                Action { text: "Personal monitors"; onClicked: root.page = "monitors" }
                            }
                            Copy { text: "Checking"; font.bold: true }
                            SettingSwitch {
                                preference: "background"
                                label: "Background checks"
                                description: "Check every five minutes while the Omarchy bar is running."
                            }
                            SettingSwitch {
                                preference: "probe"
                                label: "Extra connection check"
                                description: "Check internet reachability using Google and Cloudflare."
                            }
                            Copy { text: "Alerts"; font.bold: true }
                            SettingSwitch {
                                preference: "quiet"
                                label: "Quiet hours"
                                description: "Pause desktop alerts on a local schedule."
                            }
                            RowLayout {
                                visible: root.dataModel.quiet === true
                                Copy { text: "From" }
                                Field { id: startTime; Accessible.name: "Start time, 24 hour"; maximumLength: 5; text: root.clockText(root.dataModel.quietStart ?? 1320) }
                                Copy { text: "to" }
                                Field { id: endTime; Accessible.name: "End time, 24 hour"; maximumLength: 5; text: root.clockText(root.dataModel.quietEnd ?? 480) }
                                Action {
                                    text: "Save times"
                                    enabled: !worker.running
                                    onClicked: root.run(["schedule", startTime.text, endTime.text])
                                }
                            }
                            SettingSwitch {
                                visible: root.dataModel.quiet === true
                                preference: "digest"
                                label: "Send a digest after quiet hours"
                                description: "Summarise incident starts and recoveries in one notification."
                            }
                            Action {
                                text: root.alertsPaused ? "Resume alerts" : "Pause alerts for one hour"
                                enabled: !worker.running
                                onClicked: root.run(["snooze", String(!root.alertsPaused)])
                            }
                            Action {
                                text: worker.running && worker.command[2] === "test-alert" ? "Sending…" : "Send test alert"
                                enabled: !worker.running
                                onClicked: {
                                    root.testAlertSent = false
                                    root.run(["test-alert"])
                                }
                            }
                            Copy { visible: root.testAlertSent; text: "Test alert sent." }
                            Copy { text: "Display"; font.bold: true }
                            SettingSwitch {
                                preference: "showAll"
                                label: "Show all services on main panel"
                                description: "Include the country directory alongside your favourites."
                            }
                            Action {
                                text: previewTimer.running ? "End bar preview" : "Preview bar states"
                                onClicked: {
                                    if (previewTimer.running) previewTimer.stop()
                                    else root.previewColours()
                                }
                            }
                            Action { text: "Export or import settings"; onClicked: root.page = "transfer" }
                            Copy { text: "About"; font.bold: true }
                            RowLayout {
                                Layout.fillWidth: true
                                Action {
                                    text: worker.running && worker.command[2] === "check-update"
                                        ? "Checking for updates…" : "Check for updates"
                                    enabled: !worker.running
                                    onClicked: {
                                        root.updateResult = null
                                        root.run(["check-update"])
                                    }
                                }
                                ExternalAction {
                                    visible: !!root.updateResult?.releaseUrl
                                    destination: "View release"
                                    destinationUrl: root.updateResult?.releaseUrl || ""
                                }
                            }
                            Copy {
                                Layout.fillWidth: true
                                visible: !!root.updateResult
                                Accessible.role: Accessible.StaticText
                                text: {
                                    const result = root.updateResult
                                    if (!result) return ""
                                    if (result.updateError) return "Couldn’t check GitHub. Try again."
                                    if (result.releaseUrl)
                                        return "Canary v" + result.latestVersion + " is available. Installed v" + result.installedVersion + "."
                                    if (result.latestVersion === result.installedVersion)
                                        return "Canary v" + result.installedVersion + " is up to date."
                                    return "Installed v" + result.installedVersion + ". Latest public release is v" + result.latestVersion + "."
                                }
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.directory
                            Copy {
                                Layout.fillWidth: true
                                text: "Your coverage · " + root.coverage.alerts + " with alerts enabled · "
                                    + root.coverage.favourites + " favourites (" + root.coverage.manual + " link only)"
                                font.pixelSize: Style.font.caption
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                Action {
                                    text: root.countryLabel + " ▾"
                                    Accessible.name: "Choose provider country. Current country " + root.countryLabel
                                    enabled: !!root.dataModel.countries
                                    onClicked: {
                                        root.countryQuery = ""
                                        root.browseCountries = false
                                        root.page = "country"
                                        countrySearch.forceActiveFocus()
                                    }
                                }
                                Item { Layout.fillWidth: true }
                                Action {
                                    text: "Add my own service"
                                    onClicked: {
                                        serviceName.clear()
                                        serviceUrl.clear()
                                        root.addedServiceId = ""
                                        root.errorMessage = ""
                                        root.page = "custom"
                                        serviceName.forceActiveFocus()
                                    }
                                }
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                Field {
                                    id: serviceSearch
                                    placeholderText: "Search services"
                                    Accessible.name: "Search services"
                                    text: root.query
                                    onTextEdited: root.query = text
                                }
                                Controls.ComboBox {
                                    id: categoryPicker
                                    Layout.preferredWidth: Style.space(165)
                                    Accessible.name: "Service category"
                                    font.family: root.bar ? root.bar.fontFamily : Style.font.family
                                    font.pixelSize: Style.font.body
                                    model: root.categoryOptions
                                    currentIndex: Math.max(0, root.categoryOptions.indexOf(root.serviceCategory))
                                    onActivated: index => root.serviceCategory = index ? root.categoryOptions[index] : ""
                                    contentItem: Copy {
                                        text: categoryPicker.displayText
                                        leftPadding: Style.space(8)
                                        rightPadding: Style.space(22)
                                        verticalAlignment: Text.AlignVCenter
                                        wrapMode: Text.NoWrap
                                        elide: Text.ElideRight
                                    }
                                    indicator: Copy {
                                        x: categoryPicker.width - width - Style.space(8)
                                        y: (categoryPicker.height - height) / 2
                                        text: "▾"
                                    }
                                    background: Rectangle {
                                        radius: Style.space(5)
                                        color: Qt.alpha(root.ink, categoryPicker.down ? 0.20 : 0.06)
                                        border.color: Qt.alpha(root.ink, categoryPicker.activeFocus ? 0.7 : 0.18)
                                    }
                                    delegate: Controls.ItemDelegate {
                                        id: categoryOption
                                        required property int index
                                        required property string modelData
                                        width: categoryPicker.width
                                        text: modelData
                                        highlighted: categoryPicker.highlightedIndex === index
                                        contentItem: Copy { text: categoryOption.text }
                                        background: Rectangle {
                                            color: Qt.alpha(root.ink, categoryOption.highlighted || categoryOption.hovered ? 0.13 : 0)
                                        }
                                    }
                                    popup: Controls.Popup {
                                        y: categoryPicker.height
                                        width: categoryPicker.width
                                        padding: 1
                                        contentItem: ListView {
                                            implicitHeight: contentHeight
                                            clip: true
                                            model: categoryPicker.popup.visible ? categoryPicker.delegateModel : null
                                            currentIndex: categoryPicker.highlightedIndex
                                        }
                                        background: Rectangle {
                                            radius: Style.space(5)
                                            color: Commons.Color.popups.background
                                            border.color: Qt.alpha(root.ink, 0.20)
                                        }
                                    }
                                }
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                Repeater {
                                    model: [{kind: "", label: "All services"}, {kind: "feed", label: "Automatic alerts"},
                                            {kind: "link", label: "Manual links"}]
                                    delegate: Action {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        text: (checked ? "✓ " : "") + modelData.label
                                        checked: root.serviceKind === modelData.kind
                                        Accessible.name: modelData.label
                                        Accessible.checkable: true
                                        Accessible.checked: checked
                                        onClicked: root.serviceKind = modelData.kind
                                    }
                                }
                            }
                            Copy {
                                Layout.fillWidth: true
                                text: {
                                    if (root.serviceKind === "link")
                                        return "Open these pages to check manually. Canary has no compatible alert feed for them."
                                    if (root.serviceKind === "feed")
                                        return "These services support alerts. Choose Enable alerts to subscribe."
                                    const codes = root.dataModel.providerCountries
                                    return codes && !codes.includes(root.dataModel.country)
                                        ? "Global services are available here. Add your own local provider."
                                        : "Star a service to show it on the main panel."
                                }
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.addingCustom
                            RowLayout {
                                Action { text: "Monitor website"; onClicked: root.startTarget("website") }
                                Action { text: "Monitor device"; onClicked: root.startTarget("device") }
                            }
                            Copy { text: "Add my own service"; font.bold: true }
                            Copy {
                                Layout.fillWidth: true
                                visible: !root.addedService
                                text: root.dataModel.suggestedFeeds?.length
                                    ? "Choose a suggestion or paste a provider’s public status page or outage checker."
                                    : "Paste the provider’s public status page or outage checker."
                            }
                            Copy {
                                visible: !root.addedService && !!root.dataModel.suggestedFeeds?.length
                                text: "Suggested feeds"
                                font.bold: true
                            }
                            GridLayout {
                                Layout.fillWidth: true
                                visible: !root.addedService && !!root.dataModel.suggestedFeeds?.length
                                columns: width < Style.space(320) ? 2 : 3
                                Repeater {
                                    model: root.addingCustom && !root.addedService
                                        ? root.dataModel.suggestedFeeds || [] : []
                                    delegate: Action {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        text: modelData.name
                                        Accessible.name: "Fill in the status page for " + modelData.name
                                        enabled: !worker.running
                                        onClicked: {
                                            serviceName.text = modelData.name
                                            serviceUrl.text = modelData.url
                                            root.errorMessage = ""
                                            saveService.forceActiveFocus()
                                        }
                                    }
                                }
                            }
                            Field {
                                id: serviceName
                                visible: !root.addedService
                                enabled: !worker.running
                                maximumLength: 80
                                placeholderText: "Service name"
                                Accessible.name: "Service name"
                                onAccepted: serviceUrl.forceActiveFocus()
                            }
                            Field {
                                id: serviceUrl
                                onTextChanged: root.candidate = ""
                                visible: !root.addedService
                                enabled: !worker.running
                                maximumLength: 2048
                                placeholderText: "https://"
                                Accessible.name: "Public status or outage checker address"
                                onAccepted: { if (saveService.enabled) saveService.clicked() }
                            }
                            Action {
                                visible: !root.addedService && !root.candidate
                                enabled: !worker.running && !!serviceUrl.text.trim()
                                text: worker.running && worker.command[2] === "discover" ? "Looking…" : "Find a status feed"
                                onClicked: root.run(["discover", serviceUrl.text])
                            }
                            Copy {
                                Layout.fillWidth: true
                                visible: !!root.candidate
                                text: "Suggested status page · " + root.candidate
                            }
                            Action {
                                visible: !!root.candidate
                                text: "Use this address"
                                onClicked: {
                                    if (!serviceName.text.trim()) serviceName.text = root.candidateName
                                    serviceUrl.text = root.candidate
                                }
                            }
                            Action {
                                id: saveService
                                visible: !root.addedService
                                enabled: !worker.running && !!serviceName.text.trim() && !!serviceUrl.text.trim()
                                text: worker.running && worker.command[2] === "add-custom" ? "Checking for a feed…" : "Save to favourites"
                                onClicked: root.run(["add-custom", serviceName.text, serviceUrl.text])
                            }
                            Copy {
                                Layout.fillWidth: true
                                visible: !!root.addedService
                                text: !root.addedService ? "" : root.addedService.name
                                    + (root.addedService.kind === "feed" ? " saved. Alerts available."
                                        : " saved. Open the outage checker from Favourites.")
                            }
                            RowLayout {
                                visible: !!root.addedService
                                Action {
                                    visible: root.addedService?.kind === "feed"
                                    enabled: !worker.running
                                    text: root.addedService?.alert ? "Disable alerts" : "Enable alerts"
                                    onClicked: root.run(["alert", root.addedService.id])
                                }
                                Action {
                                    text: "Done"
                                    onClicked: {
                                        root.errorMessage = ""
                                        root.page = "favourites"
                                    }
                                }
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.confirmingRemoval
                            Copy {
                                Layout.fillWidth: true
                                text: "Remove %1?".arg(root.removingService?.name || "custom service")
                                font.bold: true
                            }
                            Copy {
                                Layout.fillWidth: true
                                visible: root.removingService?.kind === "feed"
                                text: "This also clears Canary alerts and saved incident history for this service."
                            }
                            RowLayout {
                                Action { text: "Cancel"; enabled: !worker.running; onClicked: root.goBack() }
                                Action {
                                    text: "Remove service"
                                    enabled: !worker.running && !!root.removingService?.custom
                                    onClicked: root.run(["remove-custom", root.removingServiceId])
                                }
                            }
                        }

                        Action {
                            visible: root.page === "favourites" && root.failedTargets.length > 0
                            text: "Personal checks failing · " + root.failedTargets.length + " · View monitors"
                            onClicked: root.page = "monitors"
                        }
                        Copy {
                            visible: root.page === "favourites" && root.affectedServices.length > 0
                            text: "Affected now (" + root.affectedServices.length + ")"
                            font.bold: true
                        }
                        Repeater {
                            model: root.page === "favourites" ? root.affectedServices : []
                            delegate: serviceCard
                        }
                        Copy {
                            visible: root.page === "favourites" && root.lastKnownServices.length > 0
                            text: "Last known incidents"
                            font.bold: true
                        }
                        Repeater {
                            model: root.page === "favourites" ? root.lastKnownServices : []
                            delegate: serviceCard
                        }
                        Copy {
                            visible: root.page === "favourites" && root.upcomingMaintenance.length > 0
                            text: "Upcoming maintenance"
                            font.bold: true
                        }
                        Repeater {
                            model: root.page !== "favourites" ? [] : root.maintenanceExpanded
                                ? root.upcomingMaintenance : root.upcomingMaintenance.slice(0, 1)
                            delegate: RowLayout {
                                id: maintenance
                                required property var modelData
                                Layout.fillWidth: true
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    Copy {
                                        Layout.fillWidth: true
                                        text: maintenance.modelData.name + " · " + maintenance.modelData.title
                                    }
                                    Copy {
                                        Layout.fillWidth: true
                                        font.pixelSize: Style.font.caption
                                        text: root.maintenanceTime(maintenance.modelData.start, maintenance.modelData.end)
                                            + (maintenance.modelData.retryPending ? " · Last reported schedule" : "")
                                    }
                                }
                                ExternalAction {
                                    destination: "Status page"
                                    destinationUrl: maintenance.modelData.url
                                    serviceName: maintenance.modelData.name
                                }
                            }
                        }
                        Action {
                            visible: root.page === "favourites" && root.upcomingMaintenance.length > 1
                            text: root.maintenanceExpanded ? "Show less maintenance" : "Show more maintenance"
                            onClicked: root.maintenanceExpanded = !root.maintenanceExpanded
                        }
                        Action {
                            visible: root.page === "favourites"
                            text: (root.recoveriesExpanded ? "▾ " : "▸ ") + "Resolved recently · 24h"
                                + (root.recentRecoveries.length ? " · " + root.recentRecoveries.length : "")
                            Accessible.name: "Resolved recently in the last 24 hours"
                            onClicked: root.recoveriesExpanded = !root.recoveriesExpanded
                        }
                        Copy {
                            Layout.fillWidth: true
                            visible: root.page === "favourites" && root.recoveriesExpanded && !root.recentRecoveries.length
                            text: "No recorded recoveries in the last 24 hours."
                        }
                        Repeater {
                            model: root.page === "favourites" && root.recoveriesExpanded ? root.recentRecoveries : []
                            delegate: RowLayout {
                                id: recovery
                                required property var modelData
                                Layout.fillWidth: true
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    Copy { Layout.fillWidth: true; text: recovery.modelData.name; font.bold: true }
                                    Copy { Layout.fillWidth: true; text: recovery.modelData.title }
                                    CheckTime {
                                        Layout.fillWidth: true
                                        prefix: recovery.modelData.reported ? "Provider resolved" : "Canary saw recovery"
                                        timestamp: recovery.modelData.at
                                    }
                                }
                                ExternalAction {
                                    destination: "Status page"
                                    destinationUrl: recovery.modelData.url
                                    serviceName: recovery.modelData.name
                                }
                            }
                        }
                        Copy {
                            visible: root.page === "favourites" && root.visibleServices.length > 0
                            text: root.dataModel.showAll ? "Services · favourites first" : "Favourites"
                            font.bold: true
                        }
                        Copy {
                            visible: (root.directory || (root.page === "favourites" && !root.incidentServiceIds.length))
                                     && !root.visibleServices.length
                            text: root.directory ? "No matching services" : "Use Add a service to choose favourites."
                        }
                        Repeater {
                            model: root.visibleServices
                            delegate: serviceCard
                        }
                        Component {
                            id: serviceCard
                            Rectangle {
                                id: card
                                required property var modelData
                                readonly property bool affected: root.page === "favourites"
                                    && (modelData.alert || modelData.favourite)
                                    && !!modelData.active && root.hasCurrentStatus(modelData, root.nowSeconds)
                                readonly property bool lastKnown: root.page === "favourites"
                                    && (modelData.alert || modelData.favourite)
                                    && !!modelData.cachedActive && !root.hasCurrentStatus(modelData, root.nowSeconds)
                                readonly property var incidents: affected
                                    ? modelData.details.filter(entry => entry.current) : modelData.details
                                Layout.fillWidth: true
                                implicitHeight: row.implicitHeight + Style.space(14)
                                color: Qt.alpha(root.ink, .06)
                                radius: Style.space(6)

                                RowLayout {
                                    id: row
                                    anchors.fill: parent
                                    anchors.margins: Style.space(7)
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        Copy { Layout.fillWidth: true; text: card.modelData.name; font.bold: true }
                                        Copy {
                                            Layout.fillWidth: true
                                            visible: root.directory
                                            text: card.modelData.sourceLabel || ""
                                            font.pixelSize: Style.font.caption
                                            font.bold: true
                                        }
                                        Copy {
                                            Layout.fillWidth: true
                                            text: root.incidentCardStatus(card.modelData, root.nowSeconds, card.lastKnown)
                                            font.pixelSize: Style.font.caption
                                        }
                                        Copy {
                                            Layout.fillWidth: true
                                            visible: card.affected && !card.modelData.alert
                                            text: "Alerts off for this service"
                                            font.pixelSize: Style.font.caption
                                        }
                                        Copy {
                                            Layout.fillWidth: true
                                            visible: card.modelData.pausedUntil > root.nowSeconds
                                            text: visible ? "Alerts paused until " + root.shortTime(card.modelData.pausedUntil) : ""
                                            font.pixelSize: Style.font.caption
                                        }
                                        Repeater {
                                            model: card.incidents
                                            delegate: ColumnLayout {
                                                id: incidentLine
                                                required property var modelData
                                                Layout.fillWidth: true
                                                spacing: 0
                                                Copy {
                                                    Layout.fillWidth: true
                                                    text: incidentLine.modelData.title
                                                    font.pixelSize: Style.font.caption
                                                }
                                                CheckTime {
                                                    Layout.fillWidth: true
                                                    prefix: "Last reported"
                                                    timestamp: !card.affected && incidentLine.modelData.active
                                                        ? incidentLine.modelData.confirmed || 0 : 0
                                                }
                                            }
                                        }
                                        CheckTime {
                                            Layout.fillWidth: true
                                            prefix: "Last checked"
                                            timestamp: card.affected ? card.modelData.checked : 0
                                        }
                                    }
                                    Action {
                                        text: card.modelData.favourite ? "★" : "☆"
                                        Accessible.name: (card.modelData.favourite ? "Unpin " : "Pin ") + card.modelData.name
                                        enabled: !worker.running
                                        onClicked: root.run(["favourite", card.modelData.id])
                                    }
                                    Action {
                                        visible: card.modelData.kind === "feed"
                                        text: card.modelData.alert ? "Disable alerts" : "Enable alerts"
                                        Accessible.name: text + " for " + card.modelData.name
                                        enabled: !worker.running
                                        onClicked: root.run(["alert", card.modelData.id])
                                    }
                                    ExternalAction {
                                        visible: !!card.modelData.alertHelp
                                        destination: "Provider alerts"
                                        destinationUrl: card.modelData.alertHelp || ""
                                        serviceName: card.modelData.name
                                    }
                                    ExternalAction {
                                        destination: root.serviceLinkLabel(card.modelData)
                                        destinationUrl: card.modelData.url
                                        serviceName: card.modelData.name
                                    }
                                    Action {
                                        id: moreActions
                                        visible: !!card.modelData.url
                                        text: "⋯"
                                        Accessible.name: "More actions for " + card.modelData.name
                                        enabled: !worker.running
                                        onClicked: serviceMenu.open()

                                        Controls.Menu {
                                            id: serviceMenu
                                            parent: moreActions
                                            popupType: Controls.Popup.Item
                                            x: moreActions.width - width
                                            y: moreActions.height + Style.space(3)
                                            modal: true
                                            focus: true
                                            padding: Style.space(4)
                                            background: Rectangle {
                                                radius: Style.space(5)
                                                color: Commons.Color.popups.background
                                                border.color: Qt.alpha(root.ink, .35)
                                            }
                                            Controls.MenuItem {
                                                visible: card.modelData.kind === "feed"
                                                height: visible ? implicitHeight : 0
                                                enabled: !refreshWorker.running
                                                text: "Refresh this service"
                                                onTriggered: root.run(["refresh-one", card.modelData.id])
                                            }
                                            Controls.MenuItem {
                                                visible: !!card.modelData.alert
                                                height: visible ? implicitHeight : 0
                                                text: card.modelData.pausedUntil > root.nowSeconds ? "Change pause or resume" : "Pause this service"
                                                onTriggered: {
                                                    root.detailReturn = root.page
                                                    root.pauseId = card.modelData.id
                                                    root.detailService = card.modelData.name
                                                    root.page = "pause-feed"
                                                }
                                            }
                                            Controls.MenuItem {
                                                visible: card.incidents.length > 0
                                                height: visible ? implicitHeight : 0
                                                text: "Copy incident details"
                                                onTriggered: root.run(["copy-incident", card.modelData.id])
                                            }
                                            Controls.MenuItem {
                                                visible: card.modelData.kind === "feed" && !card.modelData.noticeOnly
                                                height: visible ? implicitHeight : 0
                                                text: "Incident history"
                                                enabled: !worker.running
                                                onTriggered: {
                                                    root.detailReturn = root.page
                                                    root.detailService = card.modelData.name
                                                    root.page = "history"
                                                    root.run(["history", card.modelData.id])
                                                }
                                            }
                                            Controls.MenuItem {
                                                text: "Scan on phone"
                                                enabled: !worker.running
                                                onTriggered: root.showQr(card.modelData.name, card.modelData.url)
                                            }
                                            Controls.MenuItem {
                                                id: componentAction
                                                visible: !!card.modelData.supportsComponents
                                                height: visible ? implicitHeight : 0
                                                enabled: visible && !worker.running
                                                text: {
                                                    const count = card.modelData.alertComponents?.length || 0
                                                    return count ? "Alert components · " + count + " selected" : "Alert components"
                                                }
                                                Accessible.name: text + " for " + card.modelData.name
                                                contentItem: Copy {
                                                    text: componentAction.text
                                                    verticalAlignment: Text.AlignVCenter
                                                }
                                                background: Rectangle {
                                                    radius: Style.space(4)
                                                    color: componentAction.highlighted ? Qt.alpha(root.ink, .15) : "transparent"
                                                }
                                                onTriggered: root.openComponents(card.modelData)
                                            }
                                            Controls.MenuItem {
                                                id: removeAction
                                                visible: !!card.modelData.custom
                                                height: visible ? implicitHeight : 0
                                                text: "Remove"
                                                Accessible.name: "Remove " + card.modelData.name
                                                enabled: !worker.running && !!card.modelData.custom
                                                contentItem: Copy {
                                                    text: removeAction.text
                                                    verticalAlignment: Text.AlignVCenter
                                                }
                                                background: Rectangle {
                                                    radius: Style.space(4)
                                                    color: removeAction.highlighted ? Qt.alpha(root.ink, .15) : "transparent"
                                                }
                                                onTriggered: {
                                                    root.removalReturnPage = root.page
                                                    root.removingServiceId = card.modelData.id
                                                    root.errorMessage = ""
                                                    root.page = "remove"
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    visible: root.page === "favourites"
                    CheckTime {
                        Layout.fillWidth: true
                        prefix: "Last refresh attempt"
                        timestamp: root.dataModel.attempt || 0
                    }
                    Copy {
                        Layout.fillWidth: true
                        visible: !root.dataModel.attempt
                        text: "Awaiting first check"
                        font.pixelSize: Style.font.caption
                    }
                    Action { text: "Health"; onClicked: root.page = "health" }
                    Action { text: "Monitors"; onClicked: root.page = "monitors" }
                    Action { text: "Groups"; onClicked: root.page = "groups" }
                    Action {
                        text: "Bird status key"
                        onClicked: root.page = "status-key"
                    }
                }
            }
        }
    }
}
