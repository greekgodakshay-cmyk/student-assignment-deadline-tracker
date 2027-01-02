/* V3.0 Flagship Command Palette (Ctrl+K / Cmd+K) & Keyboard Shortcuts (?) */
(function () {
    "use strict";

    var modal = document.getElementById("cmdk-modal");
    var helpModal = document.getElementById("kbd-help-modal");
    if (!modal) return;

    var input = document.getElementById("cmdk-input");
    var listEl = document.getElementById("cmdk-results");
    var searchUrl = modal.getAttribute("data-search-url") || "/api/v1/command-search";
    var triggerBtns = document.querySelectorAll("[data-cmdk-open]");
    var items = [];
    var activeIdx = 0;
    var debounceTimer = null;

    function openCmdk() {
        closeHelp();
        modal.hidden = false;
        modal.setAttribute("aria-hidden", "false");
        input.value = "";
        input.focus();
        fetchItems("");
    }

    function closeCmdk() {
        modal.hidden = true;
        modal.setAttribute("aria-hidden", "true");
    }

    function openHelp() {
        if (!helpModal) return;
        closeCmdk();
        helpModal.hidden = false;
        helpModal.setAttribute("aria-hidden", "false");
    }

    function closeHelp() {
        if (!helpModal) return;
        helpModal.hidden = true;
        helpModal.setAttribute("aria-hidden", "true");
    }

    function renderItems() {
        listEl.innerHTML = "";
        if (!items.length) {
            var empty = document.createElement("div");
            empty.className = "cmdk-empty muted small-text";
            empty.textContent = "No matching pages, commands, or records.";
            listEl.appendChild(empty);
            return;
        }
        items.forEach(function (it, idx) {
            var a = document.createElement("a");
            a.href = it.url;
            a.className = "cmdk-item" + (idx === activeIdx ? " is-active" : "");
            a.setAttribute("role", "option");

            var left = document.createElement("div");
            var title = document.createElement("strong");
            title.textContent = it.title;
            var sub = document.createElement("div");
            sub.className = "muted small-text";
            sub.textContent = it.subtitle || "";
            left.appendChild(title);
            left.appendChild(sub);

            var badge = document.createElement("span");
            badge.className = "subject-code-tag";
            badge.textContent = it.kind || "Link";

            a.appendChild(left);
            a.appendChild(badge);
            a.addEventListener("mouseenter", function () {
                activeIdx = idx;
                updateActive();
            });
            listEl.appendChild(a);
        });
    }

    function updateActive() {
        var nodes = listEl.querySelectorAll(".cmdk-item");
        nodes.forEach(function (n, idx) {
            if (idx === activeIdx) {
                n.classList.add("is-active");
                n.scrollIntoView({ block: "nearest" });
            } else {
                n.classList.remove("is-active");
            }
        });
    }

    function fetchItems(query) {
        fetch(searchUrl + "?q=" + encodeURIComponent(query), {
            credentials: "same-origin",
            headers: { Accept: "application/json" }
        })
            .then(function (res) { return res.ok ? res.json() : { items: [] }; })
            .then(function (data) {
                items = Array.isArray(data.items) ? data.items : [];
                activeIdx = 0;
                renderItems();
            })
            .catch(function () {
                items = [];
                renderItems();
            });
    }

    triggerBtns.forEach(function (btn) {
        btn.addEventListener("click", openCmdk);
    });

    modal.addEventListener("click", function (ev) {
        if (ev.target === modal || ev.target.hasAttribute("data-cmdk-close")) {
            closeCmdk();
        }
    });

    if (helpModal) {
        helpModal.addEventListener("click", function (ev) {
            if (ev.target === helpModal || ev.target.hasAttribute("data-help-close")) {
                closeHelp();
            }
        });
    }

    input.addEventListener("input", function () {
        clearTimeout(debounceTimer);
        var val = input.value.trim();
        debounceTimer = setTimeout(function () { fetchItems(val); }, 110);
    });

    input.addEventListener("keydown", function (ev) {
        if (ev.key === "ArrowDown") {
            ev.preventDefault();
            if (items.length) { activeIdx = (activeIdx + 1) % items.length; updateActive(); }
        } else if (ev.key === "ArrowUp") {
            ev.preventDefault();
            if (items.length) { activeIdx = (activeIdx - 1 + items.length) % items.length; updateActive(); }
        } else if (ev.key === "Enter" && items[activeIdx]) {
            ev.preventDefault();
            window.location.href = items[activeIdx].url;
        } else if (ev.key === "Escape") {
            closeCmdk();
        }
    });

    document.addEventListener("keydown", function (ev) {
        var tag = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : "";
        var typing = tag === "input" || tag === "textarea" || tag === "select" || (ev.target && ev.target.isContentEditable);

        if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
            ev.preventDefault();
            if (modal.hidden) openCmdk(); else closeCmdk();
            return;
        }
        if (ev.key === "Escape") {
            closeCmdk();
            closeHelp();
            return;
        }
        if (!typing && ev.key === "?") {
            ev.preventDefault();
            if (helpModal && helpModal.hidden) openHelp(); else closeHelp();
        }
    });
})();
