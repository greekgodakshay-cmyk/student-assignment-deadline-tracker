/**
 * Lightweight, zero-dependency 3D wireframe icosahedron & orbital radar canvas.
 *
 * Uses simple 3D rotation matrices and perspective projection in plain JavaScript
 * (no Three.js, no WebGL, no CDNs). Adapts automatically to light/dark theme,
 * pauses when the tab is hidden, and respects prefers-reduced-motion while
 * allowing an explicit user toggle saved in localStorage.
 */
(function () {
    "use strict";

    var MOTION_KEY = "sat_motion_pref"; // "auto" | "on" | "off"

    function getMotionPref() {
        try {
            var val = window.localStorage.getItem(MOTION_KEY);
            if (val === "on" || val === "off" || val === "auto") {
                return val;
            }
        } catch (e) {}
        return "auto";
    }

    function saveMotionPref(val) {
        try {
            window.localStorage.setItem(MOTION_KEY, val);
        } catch (e) {}
    }

    function osPrefersReduced() {
        try {
            return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
        } catch (e) {
            return false;
        }
    }

    function shouldAnimate() {
        var pref = getMotionPref();
        if (pref === "on") {
            return true;
        }
        if (pref === "off") {
            return false;
        }
        return !osPrefersReduced();
    }

    function syncMotionUI() {
        var active = shouldAnimate();
        var pref = getMotionPref();
        var root = document.documentElement;
        root.setAttribute("data-motion", active ? "on" : "reduced");
        root.setAttribute("data-motion-pref", pref);

        var buttons = document.querySelectorAll("[data-motion-toggle]");
        buttons.forEach(function (btn) {
            btn.setAttribute("aria-pressed", active ? "true" : "false");
            var label = btn.getAttribute("data-motion-label") === "short";
            if (active) {
                btn.textContent = label ? "Pause" : "Pause Motion";
                btn.title = "Pause decorative animations";
            } else {
                btn.textContent = label ? "Play" : "Play Motion";
                btn.title = osPrefersReduced() && pref === "auto"
                    ? "Paused by Windows reduced-motion setting — click to play"
                    : "Play decorative animations";
            }
        });
    }

    // Build icosahedron vertices & edges mathematically (golden ratio)
    function createIcosahedron() {
        var t = (1 + Math.sqrt(5)) / 2;
        var raw = [
            [-1,  t,  0], [ 1,  t,  0], [-1, -t,  0], [ 1, -t,  0],
            [ 0, -1,  t], [ 0,  1,  t], [ 0, -1, -t], [ 0,  1, -t],
            [ t,  0, -1], [ t,  0,  1], [-t,  0, -1], [-t,  0,  1]
        ];
        // Normalize to unit sphere
        var verts = raw.map(function (v) {
            var len = Math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
            return [v[0] / len, v[1] / len, v[2] / len];
        });
        var edges = [];
        var i, j, dx, dy, dz, dist;
        for (i = 0; i < verts.length; i++) {
            for (j = i + 1; j < verts.length; j++) {
                dx = verts[i][0] - verts[j][0];
                dy = verts[i][1] - verts[j][1];
                dz = verts[i][2] - verts[j][2];
                dist = Math.sqrt(dx * dx + dy * dy + dz * dz);
                if (dist < 1.15) {
                    edges.push([i, j]);
                }
            }
        }
        return { verts: verts, edges: edges };
    }

    function rotatePoint(p, rx, ry) {
        var cosY = Math.cos(ry);
        var sinY = Math.sin(ry);
        var x1 = p[0] * cosY + p[2] * sinY;
        var z1 = -p[0] * sinY + p[2] * cosY;

        var cosX = Math.cos(rx);
        var sinX = Math.sin(rx);
        var y2 = p[1] * cosX - z1 * sinX;
        var z2 = p[1] * sinX + z1 * cosX;

        return [x1, y2, z2];
    }

    function initAmbient3D(canvas) {
        if (!canvas || !canvas.getContext) {
            return;
        }
        var ctx = canvas.getContext("2d");
        if (!ctx) {
            return;
        }

        var shape = createIcosahedron();
        var orbitNodes = [
            { angle: 0.4, speed: 0.008, tilt: 0.55, r: 1.28, size: 2.8, accent: "gold" },
            { angle: 2.5, speed: -0.006, tilt: -0.62, r: 1.38, size: 2.3, accent: "node" },
            { angle: 4.3, speed: 0.005, tilt: 0.18, r: 1.18, size: 2.2, accent: "emerald" }
        ];

        var state = {
            rotX: 0.42,
            rotY: 0.65,
            targetParallaxX: 0,
            targetParallaxY: 0,
            parallaxX: 0,
            parallaxY: 0,
            orbitPhase: 0,
            rafId: null,
            width: 180,
            height: 180
        };

        function getPalette() {
            var isDark = document.documentElement.getAttribute("data-theme") === "dark";
            if (isDark) {
                return {
                    edgeRgb: "201, 164, 76",
                    ringStroke: "rgba(201, 164, 76, 0.28)",
                    ringAlt: "rgba(245, 245, 245, 0.12)",
                    vertexFill: "rgba(245, 232, 194, 0.92)",
                    goldNode: "#E2C374",
                    altNode: "rgba(245, 245, 245, 0.72)",
                    emeraldNode: "#55A878",
                    glow: "rgba(201, 164, 76, 0.16)"
                };
            }
            return {
                edgeRgb: "145, 108, 24",
                ringStroke: "rgba(179, 139, 50, 0.34)",
                ringAlt: "rgba(17, 17, 17, 0.12)",
                vertexFill: "rgba(122, 92, 20, 0.9)",
                goldNode: "#B38B32",
                altNode: "rgba(17, 17, 17, 0.62)",
                emeraldNode: "#26734D",
                glow: "rgba(201, 164, 76, 0.20)"
            };
        }

        function resize() {
            var rect = canvas.getBoundingClientRect();
            var w = Math.max(96, Math.round(rect.width || 180));
            var h = Math.max(96, Math.round(rect.height || 180));
            var dpr = Math.min(window.devicePixelRatio || 1, 2);
            state.width = w;
            state.height = h;
            canvas.width = Math.round(w * dpr);
            canvas.height = Math.round(h * dpr);
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        }

        function project(pt, scale, fov, cx, cy) {
            var z = pt[2] + fov;
            var factor = fov / z;
            return {
                x: cx + pt[0] * scale * factor,
                y: cy + pt[1] * scale * factor,
                z: pt[2],
                factor: factor
            };
        }

        function drawFrame() {
            var w = state.width;
            var h = state.height;
            var cx = w / 2;
            var cy = h / 2;
            var scale = Math.min(w, h) * 0.27;
            var fov = 3.4;
            var pal = getPalette();

            ctx.clearRect(0, 0, w, h);

            // Soft central radial glow
            var grad = ctx.createRadialGradient(cx, cy, scale * 0.1, cx, cy, scale * 1.55);
            grad.addColorStop(0, pal.glow);
            grad.addColorStop(1, "rgba(0,0,0,0)");
            ctx.fillStyle = grad;
            ctx.fillRect(0, 0, w, h);

            // Subtle tilted orbital rings
            ctx.save();
            ctx.translate(cx, cy);
            ctx.rotate(-0.34 + state.parallaxX * 0.12);
            ctx.beginPath();
            ctx.ellipse(0, 0, scale * 1.38, scale * 0.46, 0, 0, Math.PI * 2);
            ctx.strokeStyle = pal.ringStroke;
            ctx.lineWidth = 1;
            ctx.stroke();

            ctx.rotate(0.88 - state.parallaxY * 0.1);
            ctx.beginPath();
            ctx.setLineDash([3, 4]);
            ctx.ellipse(0, 0, scale * 1.24, scale * 0.36, 0, 0, Math.PI * 2);
            ctx.strokeStyle = pal.ringAlt;
            ctx.lineWidth = 1;
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.restore();

            // Project icosahedron vertices
            var rx = state.rotX + state.parallaxY * 0.35;
            var ry = state.rotY + state.parallaxX * 0.35;
            var projected = shape.verts.map(function (v) {
                return project(rotatePoint(v, rx, ry), scale, fov, cx, cy);
            });

            // Draw depth-faded edges
            for (var i = 0; i < shape.edges.length; i++) {
                var a = projected[shape.edges[i][0]];
                var b = projected[shape.edges[i][1]];
                var avgZ = (a.z + b.z) * 0.5;
                var alpha = Math.max(0.16, Math.min(0.82, 0.48 + avgZ * 0.34));
                ctx.beginPath();
                ctx.moveTo(a.x, a.y);
                ctx.lineTo(b.x, b.y);
                ctx.strokeStyle = "rgba(" + pal.edgeRgb + ", " + alpha.toFixed(3) + ")";
                ctx.lineWidth = avgZ > 0 ? 1.15 : 0.7;
                ctx.stroke();
            }

            // Draw vertices with subtle depth scaling
            for (var k = 0; k < projected.length; k++) {
                var pv = projected[k];
                var dotR = Math.max(1.2, 1.9 + pv.z * 0.75);
                var dotAlpha = Math.max(0.28, Math.min(0.95, 0.62 + pv.z * 0.34));
                ctx.save();
                ctx.globalAlpha = dotAlpha;
                ctx.beginPath();
                ctx.arc(pv.x, pv.y, dotR, 0, Math.PI * 2);
                ctx.fillStyle = pal.vertexFill;
                ctx.fill();
                ctx.restore();
            }

            // Draw slowly orbiting milestone nodes
            for (var n = 0; n < orbitNodes.length; n++) {
                var node = orbitNodes[n];
                var ang = node.angle + state.orbitPhase * (node.speed / 0.008);
                var rawPos = [
                    Math.cos(ang) * node.r,
                    Math.sin(ang) * node.r * 0.34,
                    Math.sin(ang) * node.r * 0.7
                ];
                var pos = project(rotatePoint(rawPos, node.tilt, 0.25), scale, fov, cx, cy);
                ctx.beginPath();
                ctx.arc(pos.x, pos.y, node.size * (0.8 + pos.z * 0.16), 0, Math.PI * 2);
                ctx.fillStyle = node.accent === "gold"
                    ? pal.goldNode
                    : (node.accent === "emerald" ? pal.emeraldNode : pal.altNode);
                ctx.fill();
            }
        }

        function stopLoop() {
            if (state.rafId !== null) {
                window.cancelAnimationFrame(state.rafId);
                state.rafId = null;
            }
        }

        function tick() {
            state.rafId = null;
            if (!shouldAnimate() || document.hidden) {
                drawFrame();
                return;
            }
            state.rotY += 0.0055;
            state.rotX += 0.0022;
            state.orbitPhase += 0.011;
            state.parallaxX += (state.targetParallaxX - state.parallaxX) * 0.06;
            state.parallaxY += (state.targetParallaxY - state.parallaxY) * 0.06;
            drawFrame();
            state.rafId = window.requestAnimationFrame(tick);
        }

        function startOrPause() {
            stopLoop();
            drawFrame();
            if (shouldAnimate() && !document.hidden) {
                state.rafId = window.requestAnimationFrame(tick);
            }
        }

        // Subtle pointer parallax on desktop hover
        var host = canvas.parentElement || canvas;
        host.addEventListener("pointermove", function (ev) {
            var rect = host.getBoundingClientRect();
            if (!rect.width || !rect.height) {
                return;
            }
            state.targetParallaxX = ((ev.clientX - rect.left) / rect.width - 0.5) * 1.4;
            state.targetParallaxY = ((ev.clientY - rect.top) / rect.height - 0.5) * 1.4;
        });
        host.addEventListener("pointerleave", function () {
            state.targetParallaxX = 0;
            state.targetParallaxY = 0;
        });

        // React to window resize, visibility change, theme switches, and motion toggles
        window.addEventListener("resize", function () {
            resize();
            drawFrame();
        });
        document.addEventListener("visibilitychange", startOrPause);

        if (window.MutationObserver) {
            var obs = new MutationObserver(function () {
                drawFrame();
            });
            obs.observe(document.documentElement, {
                attributes: true,
                attributeFilter: ["data-theme", "data-motion"]
            });
        }

        resize();
        startOrPause();

        return startOrPause;
    }

    document.addEventListener("DOMContentLoaded", function () {
        var controllers = [];
        syncMotionUI();

        var canvases = document.querySelectorAll("[data-ambient-3d]");
        canvases.forEach(function (canvas) {
            var ctrl = initAmbient3D(canvas);
            if (typeof ctrl === "function") {
                controllers.push(ctrl);
            }
        });

        var toggleButtons = document.querySelectorAll("[data-motion-toggle]");
        toggleButtons.forEach(function (btn) {
            btn.addEventListener("click", function () {
                var next = shouldAnimate() ? "off" : "on";
                saveMotionPref(next);
                syncMotionUI();
                controllers.forEach(function (ctrl) { ctrl(); });
            });
        });

        if (window.matchMedia) {
            var mq = window.matchMedia("(prefers-reduced-motion: reduce)");
            var onChange = function () {
                if (getMotionPref() === "auto") {
                    syncMotionUI();
                    controllers.forEach(function (ctrl) { ctrl(); });
                }
            };
            if (typeof mq.addEventListener === "function") {
                mq.addEventListener("change", onChange);
            } else if (typeof mq.addListener === "function") {
                mq.addListener(onChange);
            }
        }
    });
})();
