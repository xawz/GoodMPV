pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs

// Batch changes are preview-only until the user confirms this exact backend token.
Popup {
    id: dlg
    objectName: "libraryRenameDialog"
    property var controller
    signal operationAttempted()
    property color accent: "#F59A23"
    property string libraryRoot: ""
    property var choices: []
    property var selected: ({})
    property var preview: ({})
    property var outcome: ({})
    property string stage: "choose"
    property bool busy: false
    property string notice: ""
    property string token: ""
    readonly property int pageSize: 60
    property int previewPage: 0
    readonly property bool canUndo: controller && controller.renameUndoAvailable === true
    readonly property bool canApply: !busy && token !== "" && (preview.errors || []).length === 0 &&
                                     (preview.videos || 0) > 0 && (preview.rows || []).length > 0
    width: Math.max(0, Math.min(760, parent.width - 28))
    height: Math.max(0, Math.min(620, parent.height - 28))
    anchors.centerIn: parent
    modal: true
    focus: true
    padding: 20
    closePolicy: busy ? Popup.NoAutoClose : Popup.CloseOnEscape
    background: Rectangle { radius: 14; color: "#1B1B22"; border.color: "#34343D" }

    function clearPreview() {
        if (token !== "" && controller && typeof controller.discardRename === "function") controller.discardRename(token)
        token = ""; preview = ({}); previewPage = 0
    }
    function setStage(next) {
        stage = next
        body.contentY = 0
        notice = ""
        if (stage === "edit") Qt.callLater(() => { if (dlg.opened && dlg.stage === "edit") titleEntry.forceActiveFocus() })
    }
    function showChoices(folders) {
        if (busy) return
        clearPreview()
        selected = ({}); choices = folders || []; outcome = ({})
        titleEntry.text = ""; seasonEntry.text = ""
        setStage("choose")
        open()
    }
    function choose(info) {
        if (busy) return
        if (!info || info.error) { notice = info && info.error ? info.error : "That folder could not be inspected."; return }
        if (!info.folder || !(info.count > 0)) { notice = "No supported numbered video files were found. For letter-only or arbitrary names, assign explicit episode numbers first; GoodMPV will not guess their order."; return }
        clearPreview()
        selected = info
        titleEntry.text = ""
        seasonEntry.text = info.season === undefined || info.season === null ? "" : String(info.season)
        setStage("edit")
    }
    function requestPreview() {
        if (stage !== "edit" || busy || titleEntry.text.trim() === "" || !seasonEntry.acceptableInput || seasonEntry.text === "") return
        clearPreview()
        busy = true
        try {
            const result = controller.previewRename(selected.folder, titleEntry.text, seasonEntry.text, selected.manual === true)
            preview = result || ({errors:["Could not prepare the preview."]})
            token = String(preview.token || "")
            setStage("preview")
        } catch(e) {
            notice = "Could not prepare the preview. No files were renamed."
        } finally {
            busy = false
        }
    }
    function apply() {
        if (stage !== "preview" || !canApply) return
        busy = true
        var confirmed = token
        token = ""  // prevent replay from a second click
        try {
            outcome = controller.applyRename(confirmed) || ({ok:false,error:"No result was received."})
        } catch(e) {
            outcome = {ok:false,error:"The rename could not be completed. Review the Console before retrying."}
        } finally {
            if (controller && typeof controller.discardRename === "function") controller.discardRename(confirmed)
            busy = false
        }
        operationAttempted()
        setStage("result")
    }
    function undo() {
        if (busy || !canUndo || stage !== "undo") return
        busy = true
        try {
            outcome = controller.undoRename() || ({ok:false,error:"No result was received."})
        } catch(e) {
            outcome = {ok:false,error:"Undo could not be completed. Review the Console before retrying."}
        } finally {
            busy = false
        }
        operationAttempted()
        setStage("undoResult")
    }
    function folderUrl(path) {
        var normalized = String(path).replace(/\\/g, "/")
        var parts = normalized.split("/")
        var escaped = parts.map(s => encodeURIComponent(s)).join("/")
        if (normalized.startsWith("//")) return "file:" + escaped
        return "file:///" + escaped.replace(/^([A-Za-z])%3A/, "$1:")
    }
    function localPath(url) {
        var u = String(url || "")
        if (u.indexOf("file:///") === 0) return decodeURIComponent(u.slice(8)).replace(/\//g, "\\")
        if (u.indexOf("file://") === 0) return "\\\\" + decodeURIComponent(u.slice(7)).replace(/\//g, "\\")
        return ""
    }
    onClosed: {
        clearPreview()
        stage = "choose"
        choices = []; selected = ({}); outcome = ({}); notice = ""
    }

    component DialogButton: Button {
        id: btn
        property bool primary: false
        leftPadding: 14; rightPadding: 14
        implicitHeight: 36
        contentItem: Text {
            text: btn.text; color: !btn.enabled ? "#71717D" : btn.primary ? "#141418" : "#F2F2F4"
            font.pixelSize: 13; font.weight: Font.DemiBold
            verticalAlignment: Text.AlignVCenter; horizontalAlignment: Text.AlignHCenter
        }
        background: Rectangle {
            radius: 8
            color: !btn.enabled ? "#27272D" :
                   btn.primary ? (btn.hovered ? Qt.lighter(dlg.accent, 1.08) : dlg.accent) :
                   btn.hovered ? "#34343D" : "#26262E"
            border.color: btn.primary && btn.enabled ? color : "#3A3A44"
        }
    }
    component Field: TextField {
        color: "#F2F2F4"; placeholderTextColor: "#777783"
        height: 38; leftPadding: 10; rightPadding: 10; selectByMouse: true
        font.pixelSize: 14
        background: Rectangle { radius: 8; color: "#141419"; border.color: parent.activeFocus ? dlg.accent : "#383842" }
    }
    component BodyText: Text {
        width: parent.width
        textFormat: Text.PlainText
        color: "#B9B9C5"; font.pixelSize: 13
        wrapMode: Text.Wrap
    }
    contentItem: ColumnLayout {
        spacing: 14
        Text {
            Layout.fillWidth: true
            text: "Rescan & Rename"
            color: "#F2F2F4"; font.pixelSize: 22; font.weight: Font.Bold
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: "#35353E" }
        Flickable {
            id: body
            Layout.fillWidth: true; Layout.fillHeight: true
            contentWidth: width; contentHeight: stack.implicitHeight
            clip: true; boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}
            Column {
                id: stack
                width: Math.max(0, body.width - 12)
                spacing: 14
                Column {
                    visible: dlg.stage === "choose"
                    width: parent.width; spacing: 12
                    BodyText { text: "Choose a folder containing numbered videos such as 1, 01, (1), (01), 0 (10), S01 (1), S01E01, A (1), A01, E01, Ep 01 or Episode 1. Review and confirm before any filenames change." }
                    BodyText { text: "Automatic suggestions require a consistent numbered sequence. Names containing only letters (for example A.mkv) need explicit episode numbers first; GoodMPV does not guess their order."; font.pixelSize: 12 }
                    BodyText { text: "Safe batch rename supports local Windows NTFS folders and one season folder at a time. Network shares and linked folders are not supported."; font.pixelSize: 12 }
                    Text {
                        visible: dlg.choices.length > 0
                        text: "Detected folders"; color: "#F2F2F4"; font.pixelSize: 14; font.weight: Font.DemiBold
                    }
                    Column {
                        objectName: "libraryRenameCandidates"
                        width: parent.width; spacing: 7
                        Repeater {
                            model: dlg.stage === "choose" ? dlg.choices : []
                            delegate: Button {
                                id: candidateBtn
                                objectName: "libraryRenameCandidate-" + index
                                required property var modelData
                                required property int index
                                width: parent.width
                                leftPadding: 12; rightPadding: 12; topPadding: 10; bottomPadding: 10
                                background: Rectangle { radius: 8; color: candidateBtn.hovered ? "#303039" : "#25252D"; border.color: "#393943" }
                                contentItem: Column {
                                    spacing: 4
                                    Text { width: parent.width; textFormat: Text.PlainText; wrapMode: Text.Wrap
                                        text: String(candidateBtn.modelData.label || "Folder") + "  ·  " + candidateBtn.modelData.count + " episode" + (candidateBtn.modelData.count === 1 ? "" : "s")
                                        color: "#F2F2F4"; font.pixelSize: 14; font.weight: Font.DemiBold }
                                    BodyText { text: String(candidateBtn.modelData.folder || ""); font.pixelSize: 12 }
                                }
                                onClicked: dlg.choose(candidateBtn.modelData)
                            }
                        }
                    }
                    BodyText { visible: dlg.choices.length === 0; text: "No consistent numbered episode groups are currently listed. Choose a specific folder to inspect incomplete sequences." }
                    DialogButton {
                        objectName: "libraryRenameFolderButton"
                        text: "Choose folder…"
                        enabled: !dlg.busy && dlg.libraryRoot !== ""
                        onClicked: {
                            if (dlg.libraryRoot !== "") folderPicker.currentFolder = dlg.folderUrl(dlg.libraryRoot)
                            folderPicker.open()
                        }
                    }
                }
                Column {
                    visible: dlg.stage === "edit"
                    width: parent.width; spacing: 10
                    BodyText { text: "Selected folder: " + String(dlg.selected.folder || "") }
                    BodyText { text: String(dlg.selected.count || 0) + " numbered video files detected. Their numbers will become the episode numbers." }
                    Text { text: "Exact show title"; color: "#F2F2F4"; font.pixelSize: 14; font.weight: Font.DemiBold }
                    Field {
                        id: titleEntry
                        objectName: "libraryRenameTitle"
                        width: parent.width
                        placeholderText: "Enter the show title"
                        onTextEdited: dlg.clearPreview()
                        onAccepted: dlg.requestPreview()
                    }
                    Text { text: "Season number"; color: "#F2F2F4"; font.pixelSize: 14; font.weight: Font.DemiBold }
                    Field {
                        id: seasonEntry
                        objectName: "libraryRenameSeason"
                        width: Math.min(150, parent.width)
                        placeholderText: "e.g. 1"
                        validator: IntValidator { bottom: 0; top: 99 }
                        inputMethodHints: Qt.ImhDigitsOnly
                        onTextEdited: dlg.clearPreview()
                        onAccepted: dlg.requestPreview()
                    }
                    BodyText { text: dlg.selected.season === "" ? "The season could not be inferred. Enter it explicitly; 0 means specials." : "The explicit season from the filenames is prefilled. Confirm it before continuing." }
                    BodyText { text: "Only continue if these files belong to the same show and season. Check prefixes and episode numbers in the preview. Some movies have numeric or letter-number titles. Matching subtitle sidecars are included; other files remain untouched." }
                }
                Column {
                    visible: dlg.stage === "preview"
                    width: parent.width; spacing: 10
                    BodyText { text: "Check the mapping below before changing filenames on disk. No files have been renamed yet."; color: "#F2F2F4" }
                    BodyText { text: String(dlg.selected.folder || ""); font.pixelSize: 12 }
                    Text {
                        text: Number(dlg.preview.videos || 0) + " videos  ·  " + Number(dlg.preview.sidecars || 0) + " subtitle files"
                        color: dlg.accent; font.pixelSize: 14; font.weight: Font.DemiBold
                    }
                    Repeater {
                        model: dlg.stage === "preview" ? (dlg.preview.errors || []) : []
                        BodyText { required property var modelData; text: String(modelData); color: "#FFAAAA" }
                    }
                    Repeater {
                        model: dlg.stage === "preview" ? (dlg.preview.skipped || []) : []
                        BodyText { required property var modelData; text: "Skipped: " + String(modelData); color: "#E8CA9A"; font.pixelSize: 12 }
                    }
                    RowLayout {
                        visible: (dlg.preview.rows || []).length > dlg.pageSize
                        width: parent.width; spacing: 8
                        DialogButton {
                            text: "Previous"
                            enabled: dlg.previewPage > 0
                            onClicked: dlg.previewPage--
                        }
                        Text {
                            Layout.fillWidth: true
                            horizontalAlignment: Text.AlignHCenter; color: "#B9B9C5"; font.pixelSize: 12
                            text: (dlg.previewPage * dlg.pageSize + 1) + "–" +
                                  Math.min((dlg.previewPage + 1) * dlg.pageSize, (dlg.preview.rows || []).length) +
                                  " of " + (dlg.preview.rows || []).length
                        }
                        DialogButton {
                            text: "Next"
                            enabled: (dlg.previewPage + 1) * dlg.pageSize < (dlg.preview.rows || []).length
                            onClicked: dlg.previewPage++
                        }
                    }
                    Column {
                        objectName: "libraryRenameRows"
                        width: parent.width; spacing: 6
                        Repeater {
                            model: dlg.stage === "preview" ? (dlg.preview.rows || []).slice(dlg.previewPage * dlg.pageSize, (dlg.previewPage + 1) * dlg.pageSize) : []
                            Rectangle {
                                id: previewRow
                                required property var modelData
                                required property int index
                                objectName: "libraryRenameRow-" + (dlg.previewPage * dlg.pageSize + index)
                                width: parent.width
                                height: rowText.implicitHeight + 20; radius: 8; color: "#24242C"; border.color: "#303039"
                                Column {
                                    id: rowText; x: 10; y: 10; width: parent.width - 20; spacing: 3
                                    BodyText { visible: previewRow.modelData.sidecar === true; text: "SUBTITLE"; color: "#A0A0AA"; font.pixelSize: 10; font.weight: Font.DemiBold }
                                    BodyText { text: String(previewRow.modelData.oldName || ""); color: "#AAB0BC" }
                                    BodyText { text: "→  " + String(previewRow.modelData.newName || ""); color: "#F2F2F4"; font.weight: Font.DemiBold }
                                }
                            }
                        }
                    }
                }
                Column {
                    visible: dlg.stage === "undo"
                    width: parent.width; spacing: 10
                    BodyText { text: "Undo the last successful rename from this session? GoodMPV will check that the renamed files are still unchanged and the original names are free."; color: "#F2F2F4" }
                }
                Column {
                    visible: dlg.stage === "result" || dlg.stage === "undoResult"
                    width: parent.width; spacing: 12
                    BodyText {
                        text: dlg.outcome.ok === true
                            ? (dlg.stage === "undoResult" ? "Original filenames restored. The Library is being refreshed." :
                               "Renamed " + Number(dlg.outcome.renamed || 0) + " files. The Library is being refreshed.")
                            : String(dlg.outcome.error || "The operation did not complete.")
                        color: dlg.outcome.ok === true ? "#86D9AD" : "#FFAAAA"; font.pixelSize: 15; font.weight: Font.DemiBold
                    }
                    BodyText { visible: !!dlg.outcome.warning; text: String(dlg.outcome.warning || ""); color: "#FFD19A" }
                    BodyText {
                        visible: dlg.outcome.ok !== true && String(dlg.outcome.error || "").indexOf("Recovery transaction:") >= 0
                        color: "#FFD19A"
                        text: "Stop other apps from changing this folder. Do not rename or delete temporary files or retry after restarting. Keep data/rename-journal and contact the GoodMPV maintainer with the recovery transaction ID; the journal can restore original names when safe."
                    }
                }
                BodyText {
                    visible: dlg.notice !== ""
                    text: dlg.notice; color: "#FFAAAA"
                }
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: "#35353E" }
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            DialogButton {
                objectName: "libraryRenameCancel"
                text: dlg.stage === "result" || dlg.stage === "undoResult" ? "Close" : "Cancel"
                enabled: !dlg.busy
                onClicked: dlg.close()
            }
            DialogButton {
                objectName: "libraryRenameBack"
                text: dlg.stage === "preview" || dlg.stage === "result" ? "Edit" : "Back"
                visible: dlg.stage === "edit" || dlg.stage === "preview" ||
                         (dlg.stage === "result" && dlg.outcome.ok !== true) || dlg.stage === "undo"
                enabled: !dlg.busy
                onClicked: {
                    dlg.clearPreview()
                    dlg.setStage(dlg.stage === "preview" || dlg.stage === "result" ? "edit" : "choose")
                }
            }
            Item { Layout.fillWidth: true }
            DialogButton {
                objectName: "libraryRenameUndo"
                text: dlg.stage === "undo" ? "Confirm undo" : "Undo last rename"
                visible: dlg.canUndo && (dlg.stage === "choose" || dlg.stage === "result" || dlg.stage === "undo")
                primary: dlg.stage === "undo"
                enabled: !dlg.busy
                onClicked: dlg.stage === "undo" ? dlg.undo() : dlg.setStage("undo")
            }
            DialogButton {
                objectName: "libraryRenamePreview"
                text: "Preview changes"
                visible: dlg.stage === "edit"; primary: true
                enabled: !dlg.busy && titleEntry.text.trim() !== "" && seasonEntry.text !== "" && seasonEntry.acceptableInput
                onClicked: dlg.requestPreview()
            }
            DialogButton {
                objectName: "libraryRenameApply"
                text: "Rename " + Number(dlg.preview.videos || 0) + " episodes"
                visible: dlg.stage === "preview"; primary: true
                enabled: dlg.canApply
                onClicked: dlg.apply()
            }
        }
    }
    FolderDialog {
        id: folderPicker
        objectName: "libraryRenameFolderPicker"
        title: "Choose the numbered video folder inside your Library"
        onAccepted: {
            var folder = dlg.localPath(selectedFolder)
            if (folder === "") { dlg.notice = "Choose a local Library folder."; return }
            try { dlg.choose(dlg.controller.inspectRenameFolder(folder)) }
            catch(e) { dlg.notice = "Could not inspect that folder." }
        }
    }
}
