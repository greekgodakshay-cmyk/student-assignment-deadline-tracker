/**
 * Student Assignment & Deadline Tracker V2.0 — UI Interactions & Microinteractions
 * - Show/hide password toggle
 * - Live offline email domain policy feedback (.in, .gov, .ac.in, .co.in rejected; inside.com allowed)
 * - Password strength meter
 * - Duplicate form submission prevention
 * - Restrained 3-5° cursor-responsive 3D card tilt (respects prefers-reduced-motion)
 * - Dashboard number count-up animation
 * - Scroll-reveal via IntersectionObserver
 * - Drag-and-drop document upload preview & clear
 */
(function () {
    "use strict";

    var prefersReduced = false;
    try {
        prefersReduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    } catch (e) {}

    var BLOCKED_SUFFIXES = [".gov.in", ".ac.in", ".co.in", ".gov", ".in"];

    function isBlockedDomain(email) {
        var trimmed = (email || "").trim().toLowerCase();
        if (trimmed.indexOf("@") === -1) return false;
        var domain = trimmed.split("@")[1] || "";
        domain = domain.replace(/\.+$/, "");
        for (var i = 0; i < BLOCKED_SUFFIXES.length; i++) {
            var suf = BLOCKED_SUFFIXES[i];
            var bare = suf.slice(1);
            if (domain === bare || domain.endsWith(suf)) {
                return true;
            }
        }
        return false;
    }

    document.addEventListener("DOMContentLoaded", function () {
        document.documentElement.classList.add("js-ready");

        // 1. Show / Hide Password toggles
        document.querySelectorAll("[data-toggle-password]").forEach(function (btn) {
            btn.addEventListener("click", function () {
                var targetId = btn.getAttribute("data-toggle-password");
                var input = document.getElementById(targetId);
                if (!input) return;
                var showing = input.type === "text";
                input.type = showing ? "password" : "text";
                btn.textContent = showing ? "Show" : "Hide";
                btn.setAttribute("aria-label", showing ? "Show password" : "Hide password");
            });
        });

        // 2. Live password strength meter
        var pwInput = document.querySelector("[data-strength-input]");
        var pwFill = document.getElementById("pw-strength-fill");
        var pwLabel = document.getElementById("pw-strength-label");
        if (pwInput && pwFill && pwLabel) {
            pwInput.addEventListener("input", function () {
                var val = pwInput.value || "";
                var score = 0;
                if (val.length >= 8) score++;
                if (val.length >= 12) score++;
                if (/[a-z]/.test(val) && /[A-Z]/.test(val)) score++;
                if (/\d/.test(val) || /[^A-Za-z0-9]/.test(val)) score++;
                var colors = ["#A51D35", "#C96A2E", "#C9A44C", "#4E9A68", "#26734D"];
                var labels = ["Too weak", "Weak", "Fair", "Good", "Strong"];
                pwFill.style.width = val.length ? (score * 25) + "%" : "0%";
                pwFill.style.backgroundColor = colors[score];
                pwLabel.textContent = val.length ? labels[score] : "";
            });
        }

        // 3. Live offline email domain policy feedback on registration
        var regEmail = document.getElementById("reg-email");
        var emailHint = document.getElementById("email-policy-hint");
        if (regEmail && emailHint) {
            var checkEmail = function () {
                var val = (regEmail.value || "").trim();
                if (!val) {
                    emailHint.textContent = "Offline syntax & domain policy checked automatically.";
                    emailHint.className = "field-hint";
                    return;
                }
                if (/\s/.test(val) || (val.match(/@/g) || []).length !== 1 || val.indexOf("..") !== -1) {
                    emailHint.textContent = "Please enter a valid email address (no spaces or consecutive dots).";
                    emailHint.className = "field-hint is-error";
                } else if (isBlockedDomain(val)) {
                    emailHint.textContent = "Blocked domain: .in, .gov, .gov.in, .ac.in, and .co.in addresses are not allowed for registration.";
                    emailHint.className = "field-hint is-error";
                } else if (/^[^@\s]+@[^@\s]+\.[a-z]{2,}$/i.test(val)) {
                    emailHint.textContent = "Syntax and domain policy look good.";
                    emailHint.className = "field-hint is-ok";
                } else {
                    emailHint.textContent = "Please complete your email domain (e.g., student@gmail.com).";
                    emailHint.className = "field-hint is-error";
                }
            };
            regEmail.addEventListener("input", checkEmail);
            regEmail.addEventListener("blur", checkEmail);
        }

        // 4. Prevent duplicate form submissions
        document.querySelectorAll("form[data-prevent-double-submit]").forEach(function (form) {
            form.addEventListener("submit", function (event) {
                if (event.defaultPrevented) return;
                if (form.dataset.submitting === "1") {
                    event.preventDefault();
                    return;
                }
                form.dataset.submitting = "1";
                var btns = form.querySelectorAll('button[type="submit"]');
                window.setTimeout(function () {
                    btns.forEach(function (b) { b.disabled = true; });
                }, 10);
                // Re-enable fallback if navigation doesn't happen
                window.setTimeout(function () {
                    form.dataset.submitting = "0";
                    btns.forEach(function (b) { b.disabled = false; });
                }, 8000);
            });
        });

        // 5. Restrained 3-5° cursor-responsive 3D card tilt
        if (!prefersReduced && window.matchMedia && window.matchMedia("(pointer: fine)").matches) {
            document.querySelectorAll("[data-tilt-card]").forEach(function (card) {
                var maxDeg = 4;
                card.addEventListener("pointermove", function (ev) {
                    var rect = card.getBoundingClientRect();
                    if (!rect.width || !rect.height) return;
                    var px = (ev.clientX - rect.left) / rect.width - 0.5;
                    var py = (ev.clientY - rect.top) / rect.height - 0.5;
                    var ry = (px * maxDeg * 2).toFixed(2);
                    var rx = (-py * maxDeg * 2).toFixed(2);
                    card.style.transform = "perspective(700px) rotateX(" + rx + "deg) rotateY(" + ry + "deg)";
                });
                card.addEventListener("pointerleave", function () {
                    card.style.transform = "";
                });
            });
        }

        // 6. Smooth dashboard number count-up animations
        if (!prefersReduced) {
            document.querySelectorAll("[data-count-target]").forEach(function (el) {
                var raw = parseFloat(el.getAttribute("data-count-target") || "0");
                var suffix = el.getAttribute("data-count-suffix") || "";
                if (!isFinite(raw) || raw <= 0) return;
                var isFloat = String(raw).indexOf(".") !== -1;
                var start = null;
                var dur = 520;
                var step = function (ts) {
                    if (!start) start = ts;
                    var prog = Math.min(1, (ts - start) / dur);
                    var eased = 1 - Math.pow(1 - prog, 3);
                    var val = raw * eased;
                    el.textContent = (isFloat ? val.toFixed(1) : Math.round(val)) + suffix;
                    if (prog < 1) {
                        window.requestAnimationFrame(step);
                    }
                };
                window.requestAnimationFrame(step);
            });
        }

        // 7. Scroll reveal via IntersectionObserver
        var reveals = document.querySelectorAll(".reveal-on-scroll");
        if (reveals.length) {
            if (prefersReduced || !("IntersectionObserver" in window)) {
                reveals.forEach(function (el) { el.classList.add("is-revealed"); });
            } else {
                var io = new IntersectionObserver(function (entries) {
                    entries.forEach(function (entry) {
                        if (entry.isIntersecting) {
                            entry.target.classList.add("is-revealed");
                            io.unobserve(entry.target);
                        }
                    });
                }, { threshold: 0.08 });
                reveals.forEach(function (el) { io.observe(el); });
            }
        }

        // 8. Drag-and-drop document upload preview
        document.querySelectorAll("[data-dropzone]").forEach(function (zone) {
            var input = zone.querySelector("[data-file-input]");
            var preview = zone.querySelector("[data-file-preview]");
            var nameEl = zone.querySelector("[data-file-name]");
            var metaEl = zone.querySelector("[data-file-meta]");
            var clearBtn = zone.querySelector("[data-file-clear]");
            if (!input) return;

            function formatBytes(b) {
                if (b < 1024) return b + " B";
                if (b < 1024 * 1024) return (b / 1024).toFixed(1) + " KB";
                return (b / (1024 * 1024)).toFixed(2) + " MB";
            }
            function renderPreview() {
                var file = input.files && input.files[0];
                if (!file || !preview) {
                    if (preview) preview.hidden = true;
                    return;
                }
                if (nameEl) nameEl.textContent = file.name;
                if (metaEl) metaEl.textContent = (file.type || "document") + " • " + formatBytes(file.size);
                preview.hidden = false;
            }
            input.addEventListener("change", renderPreview);
            if (clearBtn) {
                clearBtn.addEventListener("click", function () {
                    input.value = "";
                    renderPreview();
                });
            }
            ["dragenter", "dragover"].forEach(function (evName) {
                zone.addEventListener(evName, function (e) {
                    e.preventDefault();
                    zone.classList.add("is-dragover");
                });
            });
            ["dragleave", "drop"].forEach(function (evName) {
                zone.addEventListener(evName, function (e) {
                    e.preventDefault();
                    zone.classList.remove("is-dragover");
                });
            });
            zone.addEventListener("drop", function (e) {
                if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
                    input.files = e.dataTransfer.files;
                    renderPreview();
                }
            });
        });
    });
})();
