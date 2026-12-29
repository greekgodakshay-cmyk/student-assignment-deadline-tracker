(function () {
    "use strict";

    function showFormErrors(form, errors) {
        var existing = form.querySelector(".client-error-box");
        if (existing) {
            existing.remove();
        }
        if (!errors.length) {
            return;
        }
        var box = document.createElement("div");
        box.className = "client-error-box";
        box.setAttribute("role", "alert");

        var list = document.createElement("ul");
        errors.forEach(function (msg) {
            var li = document.createElement("li");
            li.textContent = msg;
            list.appendChild(li);
        });
        box.appendChild(list);
        form.prepend(box);
    }

    function validateEmail(email) {
        return /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(email);
    }

    function isValidDateString(value) {
        if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
            return false;
        }
        var parts = value.split("-");
        var year = parseInt(parts[0], 10);
        var month = parseInt(parts[1], 10);
        var day = parseInt(parts[2], 10);
        var d = new Date(Date.UTC(year, month - 1, day));
        return (
            d.getUTCFullYear() === year &&
            d.getUTCMonth() === month - 1 &&
            d.getUTCDate() === day
        );
    }

    var THEME_STORAGE_KEY = "sat_theme";
    var VALID_THEMES = ["system", "light", "dark"];

    function getStoredTheme() {
        try {
            var stored = window.localStorage.getItem(THEME_STORAGE_KEY);
            if (VALID_THEMES.indexOf(stored) !== -1) {
                return stored;
            }
        } catch (e) {}
        return "system";
    }

    function saveTheme(pref) {
        try {
            window.localStorage.setItem(THEME_STORAGE_KEY, pref);
        } catch (e) {}
    }

    function getSystemScheme() {
        if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
            return "dark";
        }
        return "light";
    }

    function syncThemeButtons(pref) {
        var buttons = document.querySelectorAll("[data-theme-option]");
        buttons.forEach(function (btn) {
            var opt = btn.getAttribute("data-theme-option");
            var active = opt === pref;
            btn.setAttribute("aria-pressed", active ? "true" : "false");
            btn.classList.toggle("is-active", active);
        });
    }

    function applyTheme(pref) {
        var normalized = VALID_THEMES.indexOf(pref) !== -1 ? pref : "system";
        var effective = normalized === "system" ? getSystemScheme() : normalized;
        var root = document.documentElement;
        root.setAttribute("data-theme-preference", normalized);
        root.setAttribute("data-theme", effective);
        root.style.colorScheme = effective;
        syncThemeButtons(normalized);
    }

    document.addEventListener("DOMContentLoaded", function () {
        // Initialize and wire System / Light / Dark theme switching
        applyTheme(getStoredTheme());

        var themeButtons = document.querySelectorAll("[data-theme-option]");
        themeButtons.forEach(function (btn) {
            btn.addEventListener("click", function () {
                var selected = btn.getAttribute("data-theme-option");
                if (VALID_THEMES.indexOf(selected) === -1) {
                    return;
                }
                saveTheme(selected);
                applyTheme(selected);
            });
        });

        if (window.matchMedia) {
            var mediaQuery = window.matchMedia("(prefers-color-scheme: dark)");
            var handleSystemChange = function () {
                if (getStoredTheme() === "system") {
                    applyTheme("system");
                }
            };
            if (typeof mediaQuery.addEventListener === "function") {
                mediaQuery.addEventListener("change", handleSystemChange);
            } else if (typeof mediaQuery.addListener === "function") {
                mediaQuery.addListener(handleSystemChange);
            }
        }

        // Auto-dismiss flash messages after 5 seconds and wire close buttons
        var flashes = document.querySelectorAll(".flash");
        flashes.forEach(function (flash) {
            var closeBtn = flash.querySelector(".flash-close");
            if (closeBtn) {
                closeBtn.addEventListener("click", function () {
                    flash.remove();
                });
            }
            window.setTimeout(function () {
                if (flash.parentNode) {
                    flash.remove();
                }
            }, 5000);
        });

        // Confirm before deleting subjects or assignments
        var confirmForms = document.querySelectorAll("form[data-confirm]");
        confirmForms.forEach(function (form) {
            form.addEventListener("submit", function (event) {
                var message = form.getAttribute("data-confirm") || "Are you sure?";
                if (!window.confirm(message)) {
                    event.preventDefault();
                }
            });
        });

        // Client-side validation mirroring server rules
        var validatedForms = document.querySelectorAll("form[data-validate]");
        validatedForms.forEach(function (form) {
            form.addEventListener("submit", function (event) {
                var kind = form.getAttribute("data-validate");
                var errors = [];

                if (kind === "register") {
                    var name = (form.name.value || "").trim();
                    var email = (form.email.value || "").trim();
                    var password = form.password.value || "";
                    var confirm = form.confirm_password.value || "";

                    if (!name) {
                        errors.push("Full name is required.");
                    } else if (name.length > 100) {
                        errors.push("Full name must be at most 100 characters.");
                    }
                    if (!email || !validateEmail(email)) {
                        errors.push("Please enter a valid email address.");
                    }
                    if (password.length < 8) {
                        errors.push("Password must be at least 8 characters long.");
                    } else if (password !== confirm) {
                        errors.push("Passwords do not match.");
                    }
                } else if (kind === "login") {
                    var loginEmail = (form.email.value || "").trim();
                    var loginPassword = form.password.value || "";
                    if (!loginEmail || !loginPassword) {
                        errors.push("Please enter both email and password.");
                    }
                } else if (kind === "subject") {
                    var subjectName = (form.subject_name.value || "").trim();
                    var subjectCode = (form.subject_code.value || "").trim();
                    if (!subjectName) {
                        errors.push("Subject name is required.");
                    } else if (subjectName.length > 100) {
                        errors.push("Subject name must be at most 100 characters.");
                    }
                    if (subjectCode.length > 30) {
                        errors.push("Subject code must be at most 30 characters.");
                    }
                } else if (kind === "assignment") {
                    var title = (form.title.value || "").trim();
                    var subjectId = (form.subject_id.value || "").trim();
                    var dueDate = (form.due_date.value || "").trim();
                    var description = (form.description.value || "").trim();
                    var priority = form.priority.value;
                    var status = form.status.value;

                    if (!title) {
                        errors.push("Assignment title is required.");
                    } else if (title.length > 150) {
                        errors.push("Assignment title must be at most 150 characters.");
                    }
                    if (!subjectId) {
                        errors.push("Please select a subject.");
                    }
                    if (!dueDate || !isValidDateString(dueDate)) {
                        errors.push("Please enter a valid due date (YYYY-MM-DD).");
                    }
                    if (["Low", "Medium", "High"].indexOf(priority) === -1) {
                        errors.push("Please select a valid priority.");
                    }
                    if (["Pending", "In Progress", "Completed"].indexOf(status) === -1) {
                        errors.push("Please select a valid status.");
                    }
                    if (description.length > 2000) {
                        errors.push("Description must be at most 2,000 characters.");
                    }
                }

                if (errors.length) {
                    event.preventDefault();
                    showFormErrors(form, errors);
                }
            });
        });

        // Header dropdown menus ("More" & Notification Bell)
        var dropdowns = document.querySelectorAll("[data-dropdown]");
        function closeAllDropdowns(except) {
            dropdowns.forEach(function (dd) {
                if (dd !== except) {
                    dd.classList.remove("is-open");
                    var btn = dd.querySelector("[data-dropdown-toggle]");
                    if (btn) {
                        btn.setAttribute("aria-expanded", "false");
                    }
                }
            });
        }
        function getCsrfTokenGlobal() {
            var meta = document.querySelector('meta[name="csrf-token"]');
            return meta ? meta.getAttribute("content") : "";
        }
        function loadNotificationPreview(panel) {
            var url = panel.getAttribute("data-preview-url");
            var body = panel.querySelector("[data-notif-body]");
            var badge = panel.querySelector("[data-notif-unread-label]");
            if (!url || !body) {
                return;
            }
            fetch(url, { headers: { Accept: "application/json" } })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (data) {
                    if (!data) {
                        return;
                    }
                    if (badge) {
                        badge.textContent = data.unread_count + " unread";
                    }
                    body.textContent = "";
                    if (!data.items || !data.items.length) {
                        var empty = document.createElement("p");
                        empty.className = "notif-empty";
                        empty.textContent = "You are all caught up.";
                        body.appendChild(empty);
                        return;
                    }
                    var ul = document.createElement("ul");
                    ul.className = "notif-mini-list";
                    data.items.forEach(function (n) {
                        var li = document.createElement("li");
                        li.className = "notif-mini-item kind-" + n.kind + (n.is_read ? "" : " is-unread");
                        var content = document.createElement("div");
                        content.className = "notif-mini-body";
                        if (n.link_url) {
                            var a = document.createElement("a");
                            a.href = n.link_url;
                            a.className = "notif-mini-title";
                            a.textContent = n.title;
                            content.appendChild(a);
                        } else if (n.assignment_id) {
                            var a2 = document.createElement("a");
                            a2.href = "/assignments/" + encodeURIComponent(n.assignment_id);
                            a2.className = "notif-mini-title";
                            a2.textContent = n.title;
                            content.appendChild(a2);
                        } else {
                            var sp = document.createElement("span");
                            sp.className = "notif-mini-title";
                            sp.textContent = n.title;
                            content.appendChild(sp);
                        }
                        var msg = document.createElement("span");
                        msg.className = "notif-mini-msg";
                        msg.textContent = n.message;
                        content.appendChild(msg);
                        li.appendChild(content);
                        if (!n.is_read) {
                            var f = document.createElement("form");
                            f.action = "/notifications/" + encodeURIComponent(n.id) + "/read";
                            f.method = "post";
                            f.className = "inline-form";
                            var hid = document.createElement("input");
                            hid.type = "hidden";
                            hid.name = "csrf_token";
                            hid.value = getCsrfTokenGlobal();
                            var next = document.createElement("input");
                            next.type = "hidden";
                            next.name = "next_url";
                            next.value = window.location.pathname + window.location.search;
                            var b = document.createElement("button");
                            b.type = "submit";
                            b.className = "btn-icon-read";
                            b.title = "Mark as read";
                            b.setAttribute("aria-label", "Mark notification as read");
                            b.textContent = "\u2713";
                            f.appendChild(hid);
                            f.appendChild(next);
                            f.appendChild(b);
                            li.appendChild(f);
                        }
                        ul.appendChild(li);
                    });
                    body.appendChild(ul);
                })
                .catch(function () {});
        }
        dropdowns.forEach(function (dd) {
            var toggle = dd.querySelector("[data-dropdown-toggle]");
            if (!toggle) {
                return;
            }
            toggle.addEventListener("click", function (event) {
                event.stopPropagation();
                var willOpen = !dd.classList.contains("is-open");
                closeAllDropdowns(dd);
                dd.classList.toggle("is-open", willOpen);
                toggle.setAttribute("aria-expanded", willOpen ? "true" : "false");
                if (willOpen) {
                    var notifPanel = dd.querySelector("[data-notif-panel]");
                    if (notifPanel) {
                        loadNotificationPreview(notifPanel);
                    }
                }
            });
        });

        // Dashboard Recent Activity loader (safe textContent rendering)
        var activityCard = document.querySelector("[data-recent-activity]");
        if (activityCard) {
            var actUrl = activityCard.getAttribute("data-url");
            var actBody = activityCard.querySelector("[data-activity-body]");
            if (actUrl && actBody) {
                fetch(actUrl, { headers: { Accept: "application/json" } })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (data) {
                        if (!data || !data.items || !data.items.length) {
                            return;
                        }
                        var ul = document.createElement("ul");
                        ul.className = "activity-compact";
                        data.items.forEach(function (ev) {
                            var li = document.createElement("li");
                            li.className = "activity-compact-item";
                            var dot = document.createElement("span");
                            dot.className = "activity-dot";
                            dot.setAttribute("aria-hidden", "true");
                            var wrap = document.createElement("div");
                            var p = document.createElement("p");
                            p.className = "activity-text";
                            p.textContent = ev.description;
                            var tm = document.createElement("span");
                            tm.className = "activity-time tabular-num";
                            tm.textContent = ev.created_at;
                            wrap.appendChild(p);
                            wrap.appendChild(tm);
                            li.appendChild(dot);
                            li.appendChild(wrap);
                            ul.appendChild(li);
                        });
                        actBody.textContent = "";
                        actBody.appendChild(ul);
                    })
                    .catch(function () {});
            }
        }
        document.addEventListener("click", function (event) {
            var inside = false;
            dropdowns.forEach(function (dd) {
                if (dd.contains(event.target)) {
                    inside = true;
                }
            });
            if (!inside) {
                closeAllDropdowns(null);
            }
        });
        document.addEventListener("keydown", function (event) {
            if (event.key === "Escape") {
                closeAllDropdowns(null);
            }
        });

        // Study Focus Timer (Pomodoro) with local chime & deduplicated persistence
        var timerRoot = document.querySelector("[data-focus-timer]");
        if (timerRoot) {
            initFocusTimer(timerRoot);
        }
    });

    function playCompletionChime() {
        try {
            var AudioCtx = window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) {
                return;
            }
            var ctx = new AudioCtx();
            var osc = ctx.createOscillator();
            var gain = ctx.createGain();
            osc.type = "sine";
            osc.frequency.setValueAtTime(587.33, ctx.currentTime);
            osc.frequency.setValueAtTime(880, ctx.currentTime + 0.16);
            gain.gain.setValueAtTime(0.08, ctx.currentTime);
            gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.55);
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start();
            osc.stop(ctx.currentTime + 0.55);
        } catch (e) {}
    }

    function generateSessionKey() {
        if (window.crypto && typeof window.crypto.randomUUID === "function") {
            return window.crypto.randomUUID();
        }
        return "sess-" + Date.now() + "-" + Math.random().toString(16).slice(2);
    }

    function formatClock(totalSeconds) {
        var clamped = Math.max(0, Math.floor(totalSeconds));
        var mins = Math.floor(clamped / 60);
        var secs = clamped % 60;
        return (mins < 10 ? "0" : "") + mins + ":" + (secs < 10 ? "0" : "") + secs;
    }

    function initFocusTimer(root) {
        var saveUrl = root.getAttribute("data-save-url");
        var displayEl = document.getElementById("timer-display");
        var modeLabelEl = document.getElementById("timer-mode-label");
        var statusEl = document.getElementById("timer-status-text");
        var feedbackEl = document.getElementById("timer-feedback");
        var ringEl = document.getElementById("timer-ring-progress");
        var startBtn = document.getElementById("timer-start-btn");
        var pauseBtn = document.getElementById("timer-pause-btn");
        var resetBtn = document.getElementById("timer-reset-btn");
        var completeBtn = document.getElementById("timer-complete-btn");
        var assignSelect = document.getElementById("focus-assignment-select");
        var customMinInput = document.getElementById("focus-custom-minutes");
        var modeTabs = root.querySelectorAll(".mode-tab");
        var circumference = 2 * Math.PI * 96;

        var modeNames = {
            focus: "Focus Session",
            short_break: "Short Break",
            long_break: "Long Break",
        };

        var state = {
            mode: "focus",
            durationMinutes: 25,
            remainingSeconds: 25 * 60,
            running: false,
            intervalId: null,
            sessionKey: generateSessionKey(),
            savedForKey: false,
        };

        function updateUI() {
            displayEl.textContent = formatClock(state.remainingSeconds);
            modeLabelEl.textContent = modeNames[state.mode] || "Focus Session";
            var total = Math.max(1, state.durationMinutes * 60);
            var progress = 1 - state.remainingSeconds / total;
            ringEl.style.strokeDasharray = circumference.toFixed(2);
            ringEl.style.strokeDashoffset = (circumference * (1 - progress)).toFixed(2);
            startBtn.textContent = state.running ? "Running..." : (state.remainingSeconds < total ? "Resume" : "Start");
            startBtn.disabled = state.running;
            pauseBtn.disabled = !state.running;
            if (state.running) {
                document.title = formatClock(state.remainingSeconds) + " — Focus Timer";
            }
        }

        function stopTicking() {
            if (state.intervalId !== null) {
                window.clearInterval(state.intervalId);
                state.intervalId = null;
            }
            state.running = false;
        }

        function setFeedback(text) {
            if (feedbackEl) {
                feedbackEl.textContent = text;
            }
        }

        function getCsrfToken() {
            var meta = document.querySelector('meta[name="csrf-token"]');
            return meta ? meta.getAttribute("content") : "";
        }

        function recordSession(manual) {
            if (state.savedForKey) {
                setFeedback("This session has already been logged.");
                return;
            }
            state.savedForKey = true;
            var payload = {
                mode: state.mode,
                duration_minutes: state.durationMinutes,
                assignment_id: assignSelect ? assignSelect.value : "",
                client_session_key: state.sessionKey,
            };
            fetch(saveUrl, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "X-CSRFToken": getCsrfToken(),
                },
                body: JSON.stringify(payload),
            })
                .then(function (resp) {
                    return resp.json().then(function (body) {
                        return { ok: resp.ok, body: body };
                    });
                })
                .then(function (result) {
                    if (!result.ok) {
                        state.savedForKey = false;
                        setFeedback(result.body.error || "Could not save focus session.");
                        return;
                    }
                    if (!manual) {
                        playCompletionChime();
                    }
                    var countEl = document.getElementById("focus-session-count");
                    var totalEl = document.getElementById("focus-total-time");
                    if (countEl) {
                        countEl.textContent = result.body.session_count;
                    }
                    if (totalEl) {
                        totalEl.textContent = result.body.total_label;
                    }
                    statusEl.textContent = "Session completed & saved";
                    setFeedback(
                        result.body.duplicate
                            ? "Duplicate prevented — session was already saved."
                            : "Saved " + state.durationMinutes + "m " + (modeNames[state.mode] || "session") + ". Reloading history..."
                    );
                    if (!result.body.duplicate) {
                        window.setTimeout(function () {
                            window.location.reload();
                        }, 900);
                    }
                })
                .catch(function () {
                    state.savedForKey = false;
                    setFeedback("Network error saving session locally. Please retry.");
                });
        }

        modeTabs.forEach(function (tab) {
            tab.addEventListener("click", function () {
                stopTicking();
                modeTabs.forEach(function (t) {
                    t.classList.remove("is-active");
                    t.setAttribute("aria-selected", "false");
                });
                tab.classList.add("is-active");
                tab.setAttribute("aria-selected", "true");
                state.mode = tab.getAttribute("data-mode") || "focus";
                state.durationMinutes = parseInt(tab.getAttribute("data-minutes"), 10) || 25;
                state.remainingSeconds = state.durationMinutes * 60;
                state.sessionKey = generateSessionKey();
                state.savedForKey = false;
                if (customMinInput) {
                    customMinInput.value = String(state.durationMinutes);
                }
                statusEl.textContent = "Ready to begin";
                setFeedback("");
                updateUI();
            });
        });

        if (customMinInput) {
            customMinInput.addEventListener("change", function () {
                if (state.running) {
                    return;
                }
                var parsed = parseInt(customMinInput.value, 10);
                if (isNaN(parsed) || parsed < 1) {
                    parsed = 1;
                } else if (parsed > 120) {
                    parsed = 120;
                }
                customMinInput.value = String(parsed);
                state.durationMinutes = parsed;
                state.remainingSeconds = parsed * 60;
                state.sessionKey = generateSessionKey();
                state.savedForKey = false;
                statusEl.textContent = "Ready to begin";
                updateUI();
            });
        }

        startBtn.addEventListener("click", function () {
            if (state.running) {
                return;
            }
            if (state.remainingSeconds <= 0) {
                state.remainingSeconds = state.durationMinutes * 60;
                state.sessionKey = generateSessionKey();
                state.savedForKey = false;
            }
            state.running = true;
            statusEl.textContent = "In progress...";
            setFeedback("");
            state.intervalId = window.setInterval(function () {
                state.remainingSeconds -= 1;
                if (state.remainingSeconds <= 0) {
                    state.remainingSeconds = 0;
                    stopTicking();
                    updateUI();
                    recordSession(false);
                    return;
                }
                updateUI();
            }, 1000);
            updateUI();
        });

        pauseBtn.addEventListener("click", function () {
            stopTicking();
            statusEl.textContent = "Paused";
            updateUI();
        });

        resetBtn.addEventListener("click", function () {
            stopTicking();
            state.remainingSeconds = state.durationMinutes * 60;
            state.sessionKey = generateSessionKey();
            state.savedForKey = false;
            statusEl.textContent = "Ready to begin";
            setFeedback("");
            document.title = "Study Focus Timer — Student Assignment Tracker";
            updateUI();
        });

        completeBtn.addEventListener("click", function () {
            stopTicking();
            state.remainingSeconds = 0;
            updateUI();
            recordSession(true);
        });

        updateUI();
    }
})();
