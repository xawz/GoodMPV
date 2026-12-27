pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs

Popup {
    id: dlg
    objectName: "libraryRenameDialog"
    property var controller
    property var catalog
    signal operationAttempted()
    property color accent: "#F59A23"
    property string libraryRoot: ""
    property bool initialReview: false
    property var choices: []
    property var manualFiles: []
    property var manualGroup: ({})
    property string manualFolder: ""
    property var selectedRows: []
    property var selectedGroup: ({})
    property var selectedChoice: ({})
    property var drafts: []
    property var preview: ({})
    property var outcome: ({})
    property string stage: "choose"
    property bool busy: false
    property string notice: ""
    property string token: ""
    property string searchKind: "all"
    property bool searchStarted: false
    property int filePage: 0
    property int groupPage: 0
    property int ignoredPage: 0
    property var ignoredTarget: ({})
    property bool noticeSuccess: false
    property int draftPage: 0
    property int previewPage: 0
    readonly property int pageSize: 40
    readonly property bool scanning: controller && controller.scanning === true
    readonly property bool canUndo: controller && controller.renameUndoAvailable === true
    readonly property bool isBulk: selectedRows.length > 1 || !!selectedGroup.folder
    readonly property bool isMovie: selectedChoice.kind === "movies"
    readonly property bool canApply: !busy && !scanning && token !== "" && (preview.errors || []).length === 0 &&
                                     (preview.videos || 0) > 0 && (preview.rows || []).length > 0
    readonly property var unresolved: controller && typeof controller.unresolvedVideos !== "undefined" ? controller.unresolvedVideos : []
    readonly property var ignored: controller && typeof controller.ignoredVideos !== "undefined" ? controller.ignoredVideos : []
    readonly property var displayedGroups: {
        var q = fileFilter.text.trim().toLowerCase()
        var groups = choices.slice()
        if (manualGroup.bulk === true && manualGroup.folder && !groups.some(g => String(g.folder).toLowerCase() === String(manualGroup.folder).toLowerCase()))
            groups.unshift(manualGroup)
        if (!q) return groups
        return groups.filter(g => {
            if ((String(g.label || "") + " " + String(g.folder || "")).toLowerCase().indexOf(q) >= 0) return true
            var files = g.files || []
            return files.some(r => rowName(r).toLowerCase().indexOf(q) >= 0)
        })
    }
    readonly property var displayedIgnored: {
        var q = ignoredFilter.text.trim().toLowerCase()
        return ignored.filter(r => !q || (rowName(r) + " " + String(r.folder || "")).toLowerCase().indexOf(q) >= 0)
    }
    readonly property var displayedFiles: {
        var seen = {}, rows = [], all = []
        for (var j=0; j<unresolved.length; ++j) all.push(unresolved[j])
        for (j=0; j<manualFiles.length; ++j) all.push(manualFiles[j])
        var q = fileFilter.text.trim().toLowerCase()
        for (var i=0; i<all.length; ++i) {
            var row = all[i], path = String(row.path || "")
            if (!path || seen[path.toLowerCase()]) continue
            seen[path.toLowerCase()] = true
            if (q && (String(row.fileName || row.file || "") + " " + String(row.folder || "")).toLowerCase().indexOf(q) < 0) continue
            rows.push(row)
        }
        return rows
    }
    readonly property var resultRows: {
        if (!catalog || stage !== "identify" || !searchStarted) return []
        var results = catalog.results || [], out = []
        for (var i=0; i<results.length; ++i) if (!isBulk || results[i].kind !== "movies") out.push(results[i])
        return out
    }
    width: Math.max(0, Math.min(800, parent.width - 28))
    height: Math.max(0, Math.min(700, parent.height - 28))
    anchors.centerIn: parent
    modal: true
    focus: true
    padding: 20
    closePolicy: busy ? Popup.NoAutoClose : Popup.CloseOnEscape
    background: Rectangle { radius: 14; color: "#1B1B22"; border.color: "#34343D" }

    function kindLabel(k) { return k === "movies" ? "Movie" : k === "anime" ? "Anime" : k === "tv" ? "TV show" : "Title" }
    function chosenLabel(c) { return String(c.title || "") + (Number(c.year || 0) > 0 ? " (" + String(c.year) + ")" : "") }
    function rowName(r) { return String(r.fileName || r.file || r.path || "") }
    function eligible(r) { return !!r && !!r.path && !!r.stamp && r.eligible !== false }
    function inDraft(path) { for (var i=0; i<drafts.length; ++i) if (drafts[i].path === path) return drafts[i]; return null }
    function removeDraft(path) { drafts = drafts.filter(d => d.path !== path); draftPage = 0; clearPreview() }
    function clearPreview() {
        if (token !== "" && controller && typeof controller.discardRename === "function") controller.discardRename(token)
        token = ""; preview = ({}); previewPage = 0
    }
    function clearDrafts() { clearPreview(); drafts = []; draftPage = 0; if (catalog) catalog.clearChoices() }
    function refreshChoices() {
        if (!controller || scanning) return
        choices = controller.renameCandidates || []
        if (manualFolder !== "") {
            try {
                var files = controller.renameFiles(manualFolder); manualFiles = files && files.length !== undefined ? files : []
                var group = controller.inspectRenameFolder(manualFolder); manualGroup = group && group.bulk === true ? group : ({})
            } catch(e) { manualFiles = []; manualGroup = ({}) }
        }
        filePage = 0; groupPage = 0; ignoredPage = 0
    }
    function setStage(next) {
        stage = next; body.contentY = 0; notice = ""; noticeSuccess = false
        if (next === "identify") Qt.callLater(() => { if (dlg.opened && dlg.stage === "identify") queryEntry.forceActiveFocus() })
    }
    function showChoices(folders, firstReview) {
        if (busy || opened) return
        clearDrafts(); if (catalog) catalog.cancel()
        selectedRows = []; selectedGroup = ({}); selectedChoice = ({})
        choices = folders || (controller ? controller.renameCandidates : []) || []
        manualFiles = []; manualGroup = ({}); manualFolder = ""; outcome = ({}); initialReview = firstReview === true
        ignoredTarget = ({}); ignoredFilter.text = ""
        queryEntry.text = ""; fileFilter.text = ""; filePage = 0; groupPage = 0; ignoredPage = 0; setStage("choose"); open()
    }
    function browseFolder(folder) {
        if (busy || scanning || !folder) return
        try {
            var rows = controller.renameFiles(folder)
            if (!rows || rows.length === undefined) { notice = "Could not safely inspect that folder."; return }
            manualFolder = folder; manualFiles = rows; filePage = 0; groupPage = 0
            var group = controller.inspectRenameFolder(folder)
            manualGroup = group && group.bulk === true ? group : ({})
            if (!rows.length) notice = "No eligible videos were found in this folder."
        } catch(e) { notice = "Could not safely inspect that folder." }
    }
    function selectFiles(rows, group) {
        if (busy || scanning || !rows || rows.length === 0) return
        for (var i=0; i<rows.length; ++i) if (!eligible(rows[i])) { notice = "A file is unavailable or changed. Rescan or choose files individually."; return }
        selectedRows = rows; selectedGroup = group || ({}); selectedChoice = ({})
        if (catalog) catalog.cancel()
        searchKind = "all"; searchStarted = false; queryEntry.text = ""; fileSeason.text = ""; fileEpisode.text = ""
        setStage("identify")
    }
    function choose(info) {
        if (!info || info.error || info.bulk === false || !info.files || !info.files.length) {
            notice = info && info.error ? String(info.error) : "This group is unavailable. Rescan or choose an individual file."; return
        }
        selectFiles(info.files, info)
    }
    function startIgnore(row) {
        if (busy || scanning || !eligible(row) || !controller || typeof controller.ignoreRenameFile !== "function") return
        if (catalog) catalog.cancel()
        ignoredTarget = row
        setStage("ignore")
    }
    function startRestore(row) {
        if (busy || scanning || !row || !row.path || !row.stamp || !controller || typeof controller.unignoreRenameFile !== "function") return
        ignoredTarget = row
        setStage("restore")
    }
    function changeIgnored(restore) {
        if (busy || scanning || stage !== (restore ? "restore" : "ignore") || !ignoredTarget.path || !ignoredTarget.stamp) return
        busy = true; var result; var path = String(ignoredTarget.path), stamp = ignoredTarget.stamp
        try { result = restore ? controller.unignoreRenameFile(path, stamp) : controller.ignoreRenameFile(path, stamp) }
        catch(e) { result = {ok:false,error:restore ? "Could not restore this file to the Library." : "Could not ignore this file."} }
        finally { busy = false }
        if (!result || result.ok !== true) {
            noticeSuccess = false; notice = String(result && result.error || "The change did not complete. Rescan or try again."); return
        }
        if (!restore) {
            var next = drafts.filter(d => String(d.path).toLowerCase() !== path.toLowerCase())
            if (next.length !== drafts.length) { clearPreview(); drafts = next; draftPage = 0 }
        }
        selectedRows = []; selectedGroup = ({}); selectedChoice = ({}); ignoredTarget = ({})
        refreshChoices(); operationAttempted(); setStage(restore ? "ignored" : "choose")
        noticeSuccess = true; notice = restore ? "Ignore preference removed." : "File ignored. The original file is unchanged."
    }
    function viewIgnored() {
        if (busy || scanning) return
        ignoredTarget = ({}); ignoredFilter.text = ""; ignoredPage = 0; setStage("ignored")
    }
    function runSearch() {
        if (stage !== "identify" || !catalog || queryEntry.text.trim().length < 2) return
        notice = ""; searchStarted = true; catalog.search(queryEntry.text.trim(), searchKind)
    }
    function changeKind(k) { searchKind = k; if (searchStarted) runSearch() }
    function pickResult(row) {
        if (stage !== "identify" || busy || !catalog || (isBulk && row.kind === "movies")) return
        try {
            var result = catalog.choose(String(row.kind), Number(row.sid))
            if (!result || !result.token || !result.title || ["movies","tv","anime"].indexOf(result.kind) < 0) {
                notice = "That result is no longer available. Search again."; return
            }
            selectedChoice = result
        } catch(e) { notice = "That result is no longer available. Search again."; return }
        var se = selectedGroup.folder ? selectedGroup.season : selectedRows[0].season, ep = selectedRows[0].episode
        fileSeason.text = se !== null && se !== undefined && String(se) !== "" && Number(se) >= 0 ? String(se) : ""
        fileEpisode.text = Number(ep) > 0 ? String(ep) : ""
        setStage("mapping")
    }
    function mappingReady() {
        if (!selectedChoice.token || !selectedRows.length || busy || scanning) return false
        if (isMovie) return selectedRows.length === 1
        if (!fileSeason.acceptableInput || fileSeason.text === "") return false
        if (!isBulk) return fileEpisode.acceptableInput && fileEpisode.text !== ""
        for (var i=0; i<selectedRows.length; ++i) if (!(Number(selectedRows[i].episode) >= 1 && Number(selectedRows[i].episode) <= 999)) return false
        return true
    }
    function addSelection() {
        if (stage !== "mapping" || !mappingReady()) return
        clearPreview(); var next = drafts.slice()
        for (var i=0; i<selectedRows.length; ++i) {
            var r = selectedRows[i]
            if (!eligible(r)) { notice = "The file is no longer eligible. Rescan before continuing."; return }
            var d = {path:String(r.path),fileName:rowName(r),stamp:r.stamp,choice:selectedChoice.token,
                title:selectedChoice.title,year:selectedChoice.year,kind:selectedChoice.kind,id:selectedChoice.id,
                season:isMovie ? "" : fileSeason.text,episode:isMovie ? "" : (isBulk ? String(r.episode) : fileEpisode.text)}
            next = next.filter(v => v.path !== d.path); next.push(d)
        }
        drafts = next; draftPage = 0; selectedRows = []; selectedGroup = ({}); selectedChoice = ({}); setStage("choose")
    }
    function requestPreview() {
        if (stage !== "choose" || busy || scanning || drafts.length === 0) return
        clearPreview(); busy = true
        try {
            var selection = drafts.map(d => ({path:d.path,stamp:d.stamp,choice:d.choice,season:d.season,episode:d.episode}))
            preview = controller.previewIdentifiedRename(selection) || ({errors:["Could not prepare the preview."]})
            token = String(preview.token || ""); setStage("preview")
        } catch(e) { notice = "Could not prepare the preview. No files were renamed." }
        finally { busy = false }
    }
    function apply() {
        if (stage !== "preview" || !canApply) return
        busy = true; var confirmed = token; token = ""
        try { outcome = controller.applyRename(confirmed) || ({ok:false,error:"No result was received."}) }
        catch(e) { outcome = {ok:false,error:"Could not complete the rename. Review the Console before retrying."} }
        finally { controller.discardRename(confirmed); busy = false }
        if (outcome.ok === true) { drafts = []; if (catalog) { catalog.cancel(); catalog.clearChoices() } }
        operationAttempted(); setStage("result")
    }
    function undo() {
        if (busy || scanning || !canUndo || stage !== "undo") return
        busy = true
        try { outcome = controller.undoRename() || ({ok:false,error:"No result was received."}) }
        catch(e) { outcome = {ok:false,error:"Undo did not complete. Review the Console before retrying."} }
        finally { busy = false }
        operationAttempted(); setStage("undoResult")
    }
    function folderUrl(path) {
        var n = String(path).replace(/\\/g, "/"), escaped = n.split("/").map(s => encodeURIComponent(s)).join("/")
        return n.startsWith("//") ? "file:" + escaped : "file:///" + escaped.replace(/^([A-Za-z])%3A/, "$1:")
    }
    function localPath(url) {
        var u = String(url || "")
        if (u.indexOf("file:///") === 0) return decodeURIComponent(u.slice(8)).replace(/\//g, "\\")
        if (u.indexOf("file://") === 0) return "\\\\" + decodeURIComponent(u.slice(7)).replace(/\//g, "\\")
        return ""
    }
    Connections {
        target: dlg.controller; ignoreUnknownSignals: true
        function onScanningChanged() { if (dlg.opened && !dlg.scanning) dlg.refreshChoices() }
        function onChanged() { if (dlg.opened && !dlg.scanning && (dlg.stage === "choose" || dlg.stage === "ignored")) dlg.choices = dlg.controller.renameCandidates || [] }
        function onRenameIgnoreChanged() { if (dlg.opened && !dlg.busy && !dlg.scanning) dlg.refreshChoices() }
    }
    onClosed: {
        clearDrafts(); if (catalog) catalog.cancel()
        stage = "choose"; choices = []; manualFiles = []; manualGroup = ({}); manualFolder = ""
        selectedRows = []; selectedGroup = ({}); selectedChoice = ({}); ignoredTarget = ({}); outcome = ({}); notice = ""; noticeSuccess = false
    }

    component DialogButton: Button {
        id: btn
        property bool primary: false
        leftPadding: 12; rightPadding: 12; implicitHeight: 36
        contentItem: Text { text: btn.text; color: !btn.enabled ? "#71717D" : btn.primary ? "#141418" : "#F2F2F4"
            font.pixelSize: 13; font.weight: Font.DemiBold; verticalAlignment: Text.AlignVCenter; horizontalAlignment: Text.AlignHCenter }
        background: Rectangle { radius: 8; color: !btn.enabled ? "#27272D" : btn.primary ? (btn.hovered ? Qt.lighter(dlg.accent, 1.08) : dlg.accent) : (btn.hovered ? "#34343D" : "#26262E"); border.color: btn.primary && btn.enabled ? color : "#3A3A44" }
    }
    component Field: TextField {
        id: f
        color: "#F2F2F4"; placeholderTextColor: "#777783"; height: 38; leftPadding: 10; rightPadding: 10
        font.pixelSize: 14; selectByMouse: true
        background: Rectangle { radius: 8; color: "#141419"; border.color: f.activeFocus ? dlg.accent : "#383842" }
    }
    component BodyText: Text {
        width: parent.width; textFormat: Text.PlainText; color: "#B9B9C5"; font.pixelSize: 13; wrapMode: Text.Wrap
    }
    component Heading: BodyText { color: "#F2F2F4"; font.pixelSize: 14; font.weight: Font.DemiBold }
    component PageNav: RowLayout {
        id: nav
        property int page: 0
        property int count: 0
        signal switchPage(int value)
        width: parent.width; visible: count > dlg.pageSize
        DialogButton { text: "Previous"; enabled: nav.page > 0; onClicked: nav.switchPage(nav.page-1) }
        Text { Layout.fillWidth: true; color: "#B9B9C5"; horizontalAlignment: Text.AlignHCenter; text: (nav.page*dlg.pageSize+1) + "–" + Math.min((nav.page+1)*dlg.pageSize,nav.count) + " of " + nav.count }
        DialogButton { text: "Next"; enabled: (nav.page+1)*dlg.pageSize < nav.count; onClicked: nav.switchPage(nav.page+1) }
    }
    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Text { Layout.fillWidth: true; text: "Rescan & Rename"; color: "#F2F2F4"; font.pixelSize: 22; font.weight: Font.Bold }
            Text { text: dlg.drafts.length ? dlg.drafts.length + " selected" : ""; color: dlg.accent; font.pixelSize: 13; font.weight: Font.DemiBold }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: "#35353E" }
        Flickable {
            id: body; Layout.fillWidth: true; Layout.fillHeight: true; contentWidth: width; contentHeight: stack.implicitHeight
            clip: true; boundsBehavior: Flickable.StopAtBounds; ScrollBar.vertical: ScrollBar {}
            Column {
                id: stack; width: Math.max(0, body.width-12); spacing: 12
                Column {
                    visible: dlg.stage === "choose"; width: parent.width; spacing: 10
                    BodyText { color: "#F2F2F4"; text: dlg.initialReview ? "GoodMPV found videos it couldn't identify on the first scan. Select the correct Simkl titles, then review the proposed names. Nothing changes until you confirm." : "Identify unresolved videos with exact Simkl titles, or inspect a specific folder. Review proposed filenames before confirming changes." }
                    BodyText { visible: dlg.scanning; text: "Scanning the Library. The list will refresh when the scan finishes."; color: "#FFD19A" }
                    Flow {
                        width: parent.width; spacing: 8
                        DialogButton { objectName: "libraryRenameRescan"; text: "Rescan library"; enabled: !dlg.busy && !dlg.scanning && !dlg.drafts.length && dlg.libraryRoot !== ""; onClicked: dlg.controller.rescan() }
                        DialogButton { objectName: "libraryRenameFolderButton"; text: "Choose folder…"; enabled: !dlg.busy && !dlg.scanning && dlg.libraryRoot !== ""; onClicked: { folderPicker.currentFolder = dlg.folderUrl(dlg.libraryRoot); folderPicker.open() } }
                        DialogButton { objectName: "libraryRenameIgnoredFiles"; text: "Ignored (" + dlg.ignored.length + ")"; enabled: !dlg.busy && !dlg.scanning && dlg.libraryRoot !== ""; onClicked: dlg.viewIgnored() }
                        DialogButton { objectName: "libraryRenameClearDrafts"; visible: dlg.drafts.length > 0; text: "Clear selections"; onClicked: dlg.clearDrafts() }
                    }
                    BodyText { visible: dlg.manualFolder !== ""; text: "Also reviewing: " + dlg.manualFolder; font.pixelSize: 12 }
                    Field { id: fileFilter; objectName: "libraryRenameFileFilter"; visible: dlg.choices.length + dlg.unresolved.length + dlg.manualFiles.length > 0; width: parent.width; placeholderText: "Filter filenames or folders"; onTextChanged: { dlg.filePage = 0; dlg.groupPage = 0 } }
                    Heading { visible: dlg.displayedGroups.length > 0; text: "Numbered groups (" + dlg.displayedGroups.length + ")" }
                    BodyText { visible: dlg.displayedGroups.length > 0; text: "Select one Simkl title and confirm the season for a group. Existing episode numbers will be preserved. Each card selects every video in that numbered group; unrelated files remain separate." }
                    PageNav { page: dlg.groupPage; count: dlg.displayedGroups.length; onSwitchPage: v => dlg.groupPage = v }
                    Column {
                        objectName: "libraryRenameCandidates"; width: parent.width; spacing: 6
                        Repeater {
                            model: dlg.stage === "choose" ? dlg.displayedGroups.slice(dlg.groupPage*dlg.pageSize,(dlg.groupPage+1)*dlg.pageSize) : []
                            delegate: Button {
                                id: groupBtn; required property var modelData; required property int index
                                objectName: "libraryRenameCandidate-" + (dlg.groupPage*dlg.pageSize+index); enabled: !dlg.scanning; width: parent.width; padding: 10
                                background: Rectangle { radius: 8; color: groupBtn.hovered ? "#303039" : "#25252D"; border.color: "#393943" }
                                contentItem: Column { spacing: 3; Heading { text: String(groupBtn.modelData.label || "Folder") + " · " + Number(groupBtn.modelData.count || 0) + " numbered videos"; font.pixelSize: 13 } BodyText { text: String(groupBtn.modelData.folder || ""); font.pixelSize: 11 } }
                                onClicked: dlg.choose(modelData)
                            }
                        }
                    }
                    Heading { text: "Unidentified files (" + dlg.unresolved.length + ")" }
                    BodyText { visible: dlg.displayedFiles.length > 0; text: "Use an individual file's Ignore button for videos that do not belong in your Library. This never deletes the file." }
                    BodyText { visible: dlg.displayedFiles.length === 0; text: dlg.scanning ? "Waiting for the scan." : fileFilter.text !== "" ? "No files match the filter." : "No unidentified files are listed. Choose a folder to review videos manually." }
                    PageNav { page: dlg.filePage; count: dlg.displayedFiles.length; onSwitchPage: v => dlg.filePage = v }
                    Column {
                        objectName: "libraryRenameUnresolved"; width: parent.width; spacing: 6
                        Repeater {
                            model: dlg.stage === "choose" ? dlg.displayedFiles.slice(dlg.filePage*dlg.pageSize,(dlg.filePage+1)*dlg.pageSize) : []
                            delegate: RowLayout {
                                id: fileRow
                                required property var modelData; required property int index
                                width: parent.width; spacing: 8
                                Button {
                                    id: fileBtn
                                    readonly property var modelData: fileRow.modelData
                                    readonly property int index: fileRow.index
                                    readonly property var draft: dlg.inDraft(String(modelData.path))
                                    objectName: "libraryRenameFile-" + (dlg.filePage*dlg.pageSize+index)
                                    Layout.fillWidth: true; padding: 10; enabled: !dlg.scanning && !dlg.busy && dlg.eligible(modelData)
                                    background: Rectangle { radius: 8; color: fileBtn.hovered ? "#303039" : "#24242B"; border.color: fileBtn.draft ? "#536B54" : "#373740" }
                                    contentItem: Column {
                                        spacing: 3
                                        Heading { text: dlg.rowName(fileBtn.modelData); font.pixelSize: 13; color: fileBtn.enabled ? "#F2F2F4" : "#92929C" }
                                        BodyText { text: String(fileBtn.modelData.folder || ""); font.pixelSize: 11 }
                                        BodyText { visible: !!fileBtn.draft || !!fileBtn.modelData.reason || !fileBtn.enabled; color: fileBtn.draft ? "#91DDA7" : "#B9B9C5"; font.pixelSize: 12; text: fileBtn.draft ? "Selected: " + dlg.chosenLabel(fileBtn.draft) + " · " + dlg.kindLabel(fileBtn.draft.kind) + (fileBtn.draft.kind !== "movies" ? " · S" + fileBtn.draft.season + " E" + fileBtn.draft.episode : "") : !fileBtn.enabled ? "Unavailable for rename" : String(fileBtn.modelData.reason || "") }
                                    }
                                    onClicked: dlg.selectFiles([modelData], ({}))
                                }
                                DialogButton {
                                    objectName: "libraryRenameIgnoreFile-" + (dlg.filePage*dlg.pageSize+fileRow.index)
                                    text: "Ignore"; enabled: !dlg.scanning && !dlg.busy && dlg.eligible(fileRow.modelData) && typeof dlg.controller.ignoreRenameFile === "function"
                                    onClicked: dlg.startIgnore(fileRow.modelData)
                                }
                            }
                        }
                    }
                    Column {
                        visible: dlg.drafts.length > 0; width: parent.width; spacing: 6
                        Heading { text: "Selected for preview (" + dlg.drafts.length + ")" }
                        PageNav { page: dlg.draftPage; count: dlg.drafts.length; onSwitchPage: v => dlg.draftPage = v }
                        Repeater {
                            model: dlg.stage === "choose" ? dlg.drafts.slice(dlg.draftPage*dlg.pageSize,(dlg.draftPage+1)*dlg.pageSize) : []
                            delegate: RowLayout {
                                width: parent.width; required property var modelData
                                Text { Layout.fillWidth: true; text: String(modelData.fileName) + " → " + dlg.chosenLabel(modelData); textFormat: Text.PlainText; color: "#B9B9C5"; font.pixelSize: 12; wrapMode: Text.Wrap }
                                DialogButton { text: "Remove"; onClicked: dlg.removeDraft(modelData.path) }
                            }
                        }
                    }
                }
                Column {
                    visible: dlg.stage === "ignored"; width: parent.width; spacing: 10
                    Heading { text: "Ignored videos (" + dlg.ignored.length + ")" }
                    BodyText { text: "Ignored-file preferences are saved here. Active ignored files are excluded from the Library and matching, never deleted or renamed. Restore a file to remove its ignore preference." }
                    Field { id: ignoredFilter; objectName: "libraryRenameIgnoredFilter"; visible: dlg.ignored.length > 0; width: parent.width; placeholderText: "Filter ignored filenames or folders"; onTextChanged: dlg.ignoredPage = 0 }
                    BodyText { visible: dlg.displayedIgnored.length === 0; text: ignoredFilter.text !== "" ? "No ignored videos match the filter." : "No ignored videos." }
                    PageNav { page: dlg.ignoredPage; count: dlg.displayedIgnored.length; onSwitchPage: v => dlg.ignoredPage = v }
                    Column {
                        objectName: "libraryRenameIgnoredRows"; width: parent.width; spacing: 6
                        Repeater {
                            model: dlg.stage === "ignored" ? dlg.displayedIgnored.slice(dlg.ignoredPage*dlg.pageSize,(dlg.ignoredPage+1)*dlg.pageSize) : []
                            delegate: Rectangle {
                                id: ignoredCard; required property var modelData; required property int index
                                width: parent.width; height: ignoredRow.implicitHeight+20; radius: 8; color: "#24242B"; border.color: "#373740"
                                RowLayout {
                                    id: ignoredRow; x: 10; y: 10; width: parent.width-20; spacing: 10
                                    Column {
                                        Layout.fillWidth: true; spacing: 3
                                        Heading { text: dlg.rowName(ignoredCard.modelData); font.pixelSize: 13 }
                                        BodyText { text: String(ignoredCard.modelData.folder || ""); font.pixelSize: 11 }
                                        BodyText { visible: !!ignoredCard.modelData.reason; text: String(ignoredCard.modelData.reason || ""); color: ignoredCard.modelData.active === true ? "#B9B9C5" : "#FFD19A"; font.pixelSize: 12 }
                                    }
                                    DialogButton {
                                        objectName: "libraryRenameRestoreFile-" + (dlg.ignoredPage*dlg.pageSize+ignoredCard.index)
                                        text: "Restore"; enabled: !dlg.busy && !dlg.scanning && !!ignoredCard.modelData.path && !!ignoredCard.modelData.stamp
                                        onClicked: dlg.startRestore(ignoredCard.modelData)
                                    }
                                }
                            }
                        }
                    }
                }
                Column {
                    visible: dlg.stage === "ignore" || dlg.stage === "restore"; width: parent.width; spacing: 10
                    Heading { text: dlg.stage === "restore" ? "Restore this file?" : "Ignore this file?" }
                    Rectangle {
                        width: parent.width; height: ignoredInfo.implicitHeight+20; radius: 8; color: "#24242B"; border.color: "#373740"
                        Column {
                            id: ignoredInfo; x: 10; y: 10; width: parent.width-20; spacing: 4
                            Heading { text: dlg.rowName(dlg.ignoredTarget) }
                            BodyText { text: String(dlg.ignoredTarget.folder || ""); font.pixelSize: 12 }
                        }
                    }
                    BodyText { text: dlg.stage === "restore" ? "GoodMPV will remove this exact saved ignore preference. If the original file is still in your Library, it can appear in scans again. Nothing is renamed or deleted." : "GoodMPV will exclude only this exact file from Library scans and matching. It will not be deleted or renamed. You can restore it anytime from Ignored in this review."; color: "#F2F2F4" }
                    BodyText { visible: dlg.stage === "ignore" && !!dlg.inDraft(String(dlg.ignoredTarget.path || "")); text: "This file will also be removed from the pending rename selection."; color: "#FFD19A" }
                }
                Column {
                    visible: dlg.stage === "identify"; width: parent.width; spacing: 10
                    Heading { text: dlg.isBulk ? "Identify " + dlg.selectedRows.length + " numbered episodes" : "Identify " + (dlg.selectedRows.length ? dlg.rowName(dlg.selectedRows[0]) : "") }
                    BodyText { text: dlg.selectedRows.length ? String(dlg.selectedRows[0].folder || "") : ""; font.pixelSize: 11 }
                    BodyText { text: "Search Simkl, then choose the exact title, type and release year. No automatic search is sent for unidentified filenames." }
                    RowLayout {
                        width: parent.width; spacing: 8
                        Field { id: queryEntry; objectName: "libraryRenameCatalogQuery"; Layout.fillWidth: true; placeholderText: "Search movies, TV shows or anime"; onAccepted: dlg.runSearch(); onTextEdited: { if (dlg.searchStarted && dlg.catalog) dlg.catalog.cancel(); dlg.searchStarted = false } }
                        DialogButton { objectName: "libraryRenameCatalogSearch"; text: "Search"; primary: true; enabled: queryEntry.text.trim().length >= 2 && !!dlg.catalog; onClicked: dlg.runSearch() }
                    }
                    Flow {
                        width: parent.width; spacing: 6
                        Repeater {
                            model: [{k:"all",t:"All"}, {k:"tv",t:"TV shows"}, {k:"anime",t:"Anime"}, {k:"movies",t:"Movies"}]
                            delegate: DialogButton { required property var modelData; visible: !dlg.isBulk || modelData.k !== "movies"; text: modelData.t; primary: dlg.searchKind === modelData.k; onClicked: dlg.changeKind(modelData.k) }
                        }
                    }
                    BodyText { visible: dlg.searchStarted && dlg.catalog && (dlg.catalog.state !== "ready" || dlg.resultRows.length === 0); text: !dlg.catalog ? "" : String(dlg.catalog.message || (dlg.catalog.state === "ready" ? "No matching titles." : "Searching Simkl…")) }
                    DialogButton { visible: dlg.searchStarted && dlg.catalog && dlg.catalog.state === "error"; text: "Try again"; onClicked: dlg.catalog.retry() }
                    Column {
                        objectName: "libraryRenameCatalogResults"; width: parent.width; spacing: 6
                        Repeater {
                            model: dlg.resultRows
                            delegate: Button {
                                id: resultBtn; required property var modelData; required property int index
                                objectName: "libraryRenameCatalogResult-" + index; width: parent.width; padding: 10
                                background: Rectangle { radius: 8; color: resultBtn.hovered ? "#303039" : "#25252D"; border.color: "#393943" }
                                contentItem: Column { spacing: 3; Heading { text: dlg.chosenLabel(resultBtn.modelData) } BodyText { text: dlg.kindLabel(resultBtn.modelData.kind) + " · Simkl #" + String(resultBtn.modelData.sid); font.pixelSize: 12 } }
                                onClicked: dlg.pickResult(modelData)
                            }
                        }
                    }
                }
                Column {
                    visible: dlg.stage === "mapping"; width: parent.width; spacing: 10
                    Heading { text: "Selected catalog title" }
                    Rectangle {
                        width: parent.width; height: matchInfo.implicitHeight+20; radius: 8; color: "#22282B"; border.color: "#465B56"
                        Column {
                            id: matchInfo; x: 10; y: 10; width: parent.width-20; spacing: 4
                            Heading { objectName: "libraryRenameTitle"; text: dlg.chosenLabel(dlg.selectedChoice); color: "#B1E1C7" }
                            BodyText { text: dlg.kindLabel(dlg.selectedChoice.kind) + " · Simkl #" + String(dlg.selectedChoice.id || ""); font.pixelSize: 12 }
                            BodyText { text: dlg.isBulk ? String(dlg.selectedRows.length) + " numbered episodes selected" : dlg.selectedRows.length ? dlg.rowName(dlg.selectedRows[0]) : ""; font.pixelSize: 12 }
                        }
                    }
                    BodyText { visible: dlg.isMovie; text: "Movies use the exact selected title and release year; no season or episode number is needed." }
                    Column {
                        visible: !dlg.isMovie; width: parent.width; spacing: 6
                        Heading { text: "Season number" }
                        Field { id: fileSeason; objectName: "libraryRenameFileSeason"; width: Math.min(170,parent.width); validator: IntValidator { bottom: 0; top: 99 } inputMethodHints: Qt.ImhDigitsOnly; placeholderText: "e.g. 1"; onAccepted: if (dlg.mappingReady()) dlg.addSelection() }
                        BodyText { text: "Confirm the season; 0 means specials." }
                        Heading { visible: !dlg.isBulk; text: "Episode number" }
                        Field { id: fileEpisode; objectName: "libraryRenameFileEpisode"; visible: !dlg.isBulk; width: Math.min(170,parent.width); validator: IntValidator { bottom: 1; top: 999 } inputMethodHints: Qt.ImhDigitsOnly; placeholderText: "e.g. 12"; onAccepted: if (dlg.mappingReady()) dlg.addSelection() }
                        BodyText { text: dlg.isBulk ? "Each existing episode number will be preserved." : "If the filename has no reliable number, enter the exact episode number manually. GoodMPV won't guess its order." }
                    }
                    BodyText { text: "Add this selection to the list. You can identify more files, remove selections, or preview everything together. Nothing has been renamed." }
                }
                Column {
                    visible: dlg.stage === "preview"; width: parent.width; spacing: 10
                    BodyText { text: "Review the exact old and new filenames. Nothing has been renamed yet."; color: "#F2F2F4" }
                    Text { textFormat: Text.PlainText; text: Number(dlg.preview.videos || 0) + " videos · " + Number(dlg.preview.sidecars || 0) + " subtitle files"; color: dlg.accent; font.pixelSize: 14; font.weight: Font.DemiBold }
                    Repeater { model: dlg.stage === "preview" ? (dlg.preview.errors || []) : []; BodyText { required property var modelData; text: String(modelData); color: "#FFAAAA" } }
                    Repeater { model: dlg.stage === "preview" ? (dlg.preview.skipped || []) : []; BodyText { required property var modelData; text: "Skipped: " + String(modelData); color: "#E8CA9A"; font.pixelSize: 12 } }
                    PageNav { page: dlg.previewPage; count: (dlg.preview.rows || []).length; onSwitchPage: v => dlg.previewPage = v }
                    Column {
                        objectName: "libraryRenameRows"; width: parent.width; spacing: 6
                        Repeater {
                            model: dlg.stage === "preview" ? (dlg.preview.rows || []).slice(dlg.previewPage*dlg.pageSize,(dlg.previewPage+1)*dlg.pageSize) : []
                            Rectangle {
                                id: previewRow; required property var modelData; required property int index
                                objectName: "libraryRenameRow-" + (dlg.previewPage*dlg.pageSize+index)
                                width: parent.width; height: rowText.implicitHeight+20; radius: 8; color: "#24242C"; border.color: "#303039"
                                Column {
                                    id: rowText; x: 10; y: 10; width: parent.width-20; spacing: 3
                                    BodyText { visible: previewRow.modelData.sidecar === true; text: "SUBTITLE"; color: "#A0A0AA"; font.pixelSize: 10 }
                                    BodyText { visible: !!previewRow.modelData.folder; text: String(previewRow.modelData.folder || ""); color: "#92939E"; font.pixelSize: 11 }
                                    BodyText { text: String(previewRow.modelData.oldName || ""); color: "#AAB0BC" }
                                    BodyText { text: "→ " + String(previewRow.modelData.newName || ""); color: "#F2F2F4"; font.weight: Font.DemiBold }
                                }
                            }
                        }
                    }
                }
                Column {
                    visible: dlg.stage === "undo"; width: parent.width; spacing: 10
                    BodyText { text: "Undo the last successful rename? GoodMPV will check that renamed files are unchanged and their original names are free."; color: "#F2F2F4" }
                }
                Column {
                    visible: dlg.stage === "result" || dlg.stage === "undoResult"; width: parent.width; spacing: 10
                    BodyText { text: dlg.outcome.ok === true ? (dlg.stage === "undoResult" ? "Original filenames restored." : "Renamed " + Number(dlg.outcome.renamed || 0) + " files.") : String(dlg.outcome.error || "The operation did not complete."); color: dlg.outcome.ok === true ? "#86D9AD" : "#FFAAAA"; font.pixelSize: 15; font.weight: Font.DemiBold }
                    BodyText { visible: dlg.outcome.ok === true && dlg.scanning; text: "Refreshing the Library…" }
                    BodyText { visible: !!dlg.outcome.warning; text: String(dlg.outcome.warning || ""); color: "#FFD19A" }
                    BodyText { visible: dlg.outcome.ok !== true && String(dlg.outcome.error || "").indexOf("Recovery transaction:") >= 0; color: "#FFD19A"; text: "Do not rename or delete temporary files. Keep the rename journal and contact the maintainer with the recovery transaction ID." }
                }
                BodyText { visible: dlg.notice !== ""; text: dlg.notice; color: dlg.noticeSuccess ? "#86D9AD" : "#FFAAAA" }
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: "#35353E" }
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            DialogButton { objectName: "libraryRenameCancel"; text: dlg.stage === "result" || dlg.stage === "undoResult" ? "Close" : dlg.initialReview && dlg.stage === "choose" && !dlg.drafts.length ? "Review later" : "Cancel"; enabled: !dlg.busy; onClicked: dlg.close() }
            DialogButton {
                objectName: "libraryRenameBack"; text: dlg.stage === "result" || dlg.stage === "undoResult" ? "Review more" : "Back"
                visible: dlg.stage !== "choose"; enabled: !dlg.busy && !(dlg.scanning && (dlg.stage === "result" || dlg.stage === "undoResult"))
                onClicked: {
                    if (dlg.stage === "mapping") { dlg.setStage("identify"); return }
                    if (dlg.stage === "restore") { dlg.ignoredTarget = ({}); dlg.setStage("ignored"); return }
                    if (dlg.stage === "ignore") dlg.ignoredTarget = ({})
                    if (dlg.stage === "identify" && dlg.catalog) dlg.catalog.cancel()
                    dlg.clearPreview(); dlg.refreshChoices(); dlg.setStage("choose")
                }
            }
            Item { Layout.fillWidth: true }
            DialogButton { objectName: "libraryRenameUndo"; text: dlg.stage === "undo" ? "Confirm undo" : "Undo last rename"; visible: dlg.canUndo && !dlg.drafts.length && (dlg.stage === "choose" || dlg.stage === "result" || dlg.stage === "undo"); primary: dlg.stage === "undo"; enabled: !dlg.busy && !dlg.scanning; onClicked: dlg.stage === "undo" ? dlg.undo() : dlg.setStage("undo") }
            DialogButton { objectName: "libraryRenameIgnoreSelected"; text: "Ignore file"; visible: dlg.stage === "identify" && !dlg.isBulk && dlg.selectedRows.length === 1; enabled: !dlg.busy && !dlg.scanning && dlg.selectedRows.length === 1 && dlg.eligible(dlg.selectedRows[0]); onClicked: dlg.startIgnore(dlg.selectedRows[0]) }
            DialogButton { objectName: "libraryRenameConfirmIgnore"; text: "Confirm ignore"; visible: dlg.stage === "ignore"; primary: true; enabled: !dlg.busy && !dlg.scanning && !!dlg.ignoredTarget.path && !!dlg.ignoredTarget.stamp; onClicked: dlg.changeIgnored(false) }
            DialogButton { objectName: "libraryRenameConfirmRestore"; text: "Confirm restore"; visible: dlg.stage === "restore"; primary: true; enabled: !dlg.busy && !dlg.scanning && !!dlg.ignoredTarget.path && !!dlg.ignoredTarget.stamp; onClicked: dlg.changeIgnored(true) }
            DialogButton { objectName: "libraryRenameAddFile"; text: dlg.isBulk ? "Add episodes" : "Add file"; visible: dlg.stage === "mapping"; primary: true; enabled: dlg.mappingReady(); onClicked: dlg.addSelection() }
            DialogButton { objectName: "libraryRenamePreview"; text: "Preview " + dlg.drafts.length + (dlg.drafts.length === 1 ? " file" : " files"); visible: dlg.stage === "choose" && dlg.drafts.length > 0; primary: true; enabled: !dlg.busy && !dlg.scanning; onClicked: dlg.requestPreview() }
            DialogButton { objectName: "libraryRenameApply"; text: "Rename " + Number(dlg.preview.videos || 0) + (Number(dlg.preview.videos || 0) === 1 ? " video" : " videos"); visible: dlg.stage === "preview"; primary: true; enabled: dlg.canApply; onClicked: dlg.apply() }
        }
    }
    FolderDialog {
        id: folderPicker; objectName: "libraryRenameFolderPicker"; title: "Choose a folder inside your Library"
        onAccepted: { var folder = dlg.localPath(selectedFolder); if (!folder) dlg.notice = "Choose a local Library folder."; else dlg.browseFolder(folder) }
    }
}
