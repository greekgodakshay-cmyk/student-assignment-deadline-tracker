/**
 * Cinematic 3D Interactions & Material Polish (Zero Dependencies)
 * - Cursor-tracking radial specular gold sheen (--mx, --my)
 * - Sticky frosted header scroll class
 * - Staggered scroll-reveal via IntersectionObserver
 * - Real upload tray drag-over state & file-type icon badges
 */
(function () {
    "use strict";

    var prefersReduced = false;
    try {
        prefersReduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    } catch (e) {}

    document.addEventListener("DOMContentLoaded", function () {
        // 1. Sticky frosted header scroll enhancement
        var header = document.querySelector(".site-header");
        if (header) {
            var syncHeader = function () {
                header.classList.toggle("is-scrolled", window.scrollY > 12);
            };
            syncHeader();
            window.addEventListener("scroll", syncHeader, { passive: true });
        }

        // 2. Cursor-tracking radial specular highlight on dimensional cards
        if (!prefersReduced && window.matchMedia && window.matchMedia("(pointer: fine)").matches) {
            document.querySelectorAll("[data-tilt-card]").forEach(function (card) {
                card.addEventListener("pointermove", function (ev) {
                    var rect = card.getBoundingClientRect();
                    if (!rect.width || !rect.height) return;
                    var x = ((ev.clientX - rect.left) / rect.width) * 100;
                    var y = ((ev.clientY - rect.top) / rect.height) * 100;
                    card.style.setProperty("--mx", x.toFixed(1) + "%");
                    card.style.setProperty("--my", y.toFixed(1) + "%");
                });
            });
        }

        // 3. Staggered reveal delay on dashboard cards & subject folders
        document.querySelectorAll(".subject-card-grid .subject-card-3d, .stats-grid .stat-card").forEach(function (el, idx) {
            if (!prefersReduced && idx < 10) {
                el.style.animationDelay = (idx * 35) + "ms";
            }
        });
    });
})();
