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
    });
})();
