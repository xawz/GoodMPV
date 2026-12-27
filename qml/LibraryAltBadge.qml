import QtQuick

// The Hub owns this exact existing Arabic-subtitle badge implementation.
// Only a current My List row with its original target can instantiate it.
Loader {
    id: badge
    property Component factory: null
    property var card: ({})
    property bool inView: false
    readonly property var raw: card && card.arCard ? card.arCard : ({})
    readonly property bool exactTarget: String(raw.arPath || "") !== "" || (!!raw.arQuery && raw.arQuery.kind === "episode" &&
        Number(raw.arQuery.season) >= 0 && Number(raw.arQuery.episode) > 0)
    active: factory !== null && inView && card && !!card.arCard && raw.arWatched !== true && exactTarget
    sourceComponent: active ? factory : null
    z: 10
    onLoaded: {
        item.path = Qt.binding(function() { return String(badge.raw.arPath || "") })
        item.query = Qt.binding(function() { return badge.raw.arQuery || ({}) })
        item.target = Qt.binding(function() { return String(badge.raw.arTarget || badge.raw.cap || "") })
        item.requestInView = Qt.binding(function() { return badge.active && badge.inView })
    }
}
