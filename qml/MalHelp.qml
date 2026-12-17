// "How do I get a MyAnimeList client ID?", same look as the Simkl one.
SimklHelp {
    id: mh
    lines: [
        "Sign in on myanimelist.net, then open <a href=\"https://myanimelist.net/apiconfig\" style=\"color:" + accent + ";text-decoration:none\">myanimelist.net/apiconfig</a> and press <b>Create ID</b>.",
        "<b>App Name</b>: anything, for example <b>GoodMPV</b>. <b>App Type</b>: choose <b>other</b>. This one matters.",
        "<b>App Redirect URL</b>: exactly <b>" + mal.redirect + "</b> <a href=\"copy\" style=\"color:" + accent + ";text-decoration:none\">" + (copied ? "Copied" : "Copy") + "</a>",
        "The rest is up to you: a short description, any homepage address, <b>non-commercial</b>, your name, and <b>hobbyist</b> as the purpose. Agree and submit.",
        "Open the app you just made, copy its <b>Client ID</b>, paste it in the box above and press <b>" + buttonName + "</b>. Your browser then asks you to allow it."
    ]
}
