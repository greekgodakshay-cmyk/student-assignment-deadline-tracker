/**
 * Lightweight, zero-dependency 3D wireframe icosahedron & interactive Academic Radar.
 *
 * Uses simple 3D rotation matrices and perspective projection in plain JavaScript
 * (no Three.js, no WebGL, no CDNs). Visualizes real active assignment data on tilted
 * orbital rings, adapts automatically to light/dark theme, runs smoothly in a
 * continuous silent loop with no visible controls, and pauses when the tab is hidden.
 */
(function () {
    "use strict";

    function shouldAnimate() {
        try {
            return !(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
        } catch (e) {
            return true;
        }
    }

    function syncMotionUI() {
        document.documentElement.setAttribute("data-motion", "on");
    }

    // Build icosahedron vertices & edges mathematically (golden ratio)
    function createIcosahedron() {
        var t = (1 + Math.sqrt(5)) / 2;
        var raw = [
            [-1,  t,  0], [ 1,  t,  0], [-1, -t,  0], [ 1, -t,  0],
            [ 0, -1,  t], [ 0,  1,  t], [ 0, -1, -t], [ 0,  1, -t],
            [ t,  0, -1], [ t,  0,  1], [-t,  0, -1], [-t,  0,  1]
        ];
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

    function readRadarPayload(stage) {
        var fallback = {
            summary: { total: 0, pending: 0, in_progress: 0, completed: 0, overdue: 0, due_soon: 0, active: 0 },
            status_text: "No assignments yet",
            nodes: []
        };
        if (!stage) {
            return fallback;
        }
        var scriptEl = stage.querySelector("[data-radar-payload]");
        if (!scriptEl) {
            return fallback;
        }
        try {
            var parsed = JSON.parse(scriptEl.textContent || "{}");
            if (!parsed || typeof parsed !== "object") {
                return fallback;
            }
            return {
                summary: parsed.summary || fallback.summary,
                status_text: parsed.status_text || fallback.status_text,
                nodes: Array.isArray(parsed.nodes) ? parsed.nodes : []
            };
        } catch (e) {
            return fallback;
        }
    }

    function buildOrbitNodes(items) {
        if (!items.length) {
            return [];
        }
        var groups = { inner: [], middle: [], outer: [] };
        items.forEach(function (item) {
            if (item.state === "overdue" || item.state === "due_today") {
                groups.inner.push(item);
            } else if (item.state === "soon") {
                groups.middle.push(item);
            } else {
                groups.outer.push(item);
            }
        });

        var result = [];
        var specs = [
            { key: "inner", radius: 1.10, tilt: 0.48, speed: 0.55, offset: 0.4 },
            { key: "middle", radius: 1.30, tilt: -0.46, speed: 0.36, offset: 1.1 },
            { key: "outer", radius: 1.46, tilt: 0.22, speed: -0.26, offset: 2.0 }
        ];

        specs.forEach(function (spec) {
            var list = groups[spec.key];
            var count = list.length;
            list.forEach(function (item, idx) {
                var prioritySize = item.priority === "High" ? 4.4 : (item.priority === "Medium" ? 3.5 : 2.9);
                result.push({
                    data: item,
                    ring: spec.key,
                    angle: spec.offset + (idx * (Math.PI * 2)) / Math.max(1, count),
                    speed: spec.speed,
                    tilt: spec.tilt,
                    r: spec.radius,
                    size: prioritySize
                });
            });
        });

        return result;
    }

    function initAmbient3D(canvas) {
        if (!canvas || !canvas.getContext) {
            return null;
        }
        var ctx = canvas.getContext("2d");
        if (!ctx) {
            return null;
        }

        var stage = canvas.closest("[data-radar-stage]") || canvas.parentElement;
        var statusEl = stage ? stage.querySelector("[data-radar-status]") : null;
        var hintEl = stage ? stage.querySelector("[data-radar-hint]") : null;
        var payload = readRadarPayload(stage);
        var summary = payload.summary || {};
        var isEmpty = (summary.total || 0) === 0;
        var isAllCaughtUp = !isEmpty && (summary.active || 0) === 0;
        var orbitNodes = buildOrbitNodes(payload.nodes);

        if (stage) {
            stage.classList.toggle("is-all-caught-up", isAllCaughtUp);
            stage.classList.toggle("is-has-overdue", (summary.overdue || 0) > 0);
            stage.classList.toggle("is-empty", isEmpty);
        }

        var shape = createIcosahedron();

        var state = {
            rotX: 0.42,
            rotY: 0.65,
            targetParallaxX: 0,
            targetParallaxY: 0,
            parallaxX: 0,
            parallaxY: 0,
            orbitPhase: 0,
            pulsePhase: 0,
            rafId: null,
            width: 200,
            height: 140,
            hoveredIndex: -1,
            selectedIndex: -1,
            lastProjectedNodes: []
        };

        function getActiveIndex() {
            if (state.hoveredIndex >= 0 && state.hoveredIndex < orbitNodes.length) {
                return state.hoveredIndex;
            }
            if (state.selectedIndex >= 0 && state.selectedIndex < orbitNodes.length) {
                return state.selectedIndex;
            }
            return -1;
        }

        function updateReadout() {
            if (!statusEl) {
                return;
            }
            var idx = getActiveIndex();
            if (idx < 0) {
                statusEl.textContent = payload.status_text;
                statusEl.removeAttribute("data-state");
                if (hintEl) {
                    var isNarrow = window.innerWidth <= 720;
                    hintEl.textContent = orbitNodes.length > 0
                        ? (isNarrow ? "Tap a dot to inspect" : "Hover or arrow keys")
                        : "";
                }
                canvas.style.cursor = "default";
                canvas.setAttribute("aria-label", "Academic Radar: " + payload.status_text);
                return;
            }

            var item = orbitNodes[idx].data;
            statusEl.textContent = item.title;
            statusEl.setAttribute("data-state", item.state);

            var detailText = item.subject + " \u00b7 " + item.due_label;
            if (hintEl) {
                hintEl.textContent = "";
                var info = document.createElement("span");
                info.textContent = detailText;
                hintEl.appendChild(info);
                if (item.url) {
                    var sep = document.createTextNode(" ");
                    var link = document.createElement("a");
                    link.href = item.url;
                    link.className = "radar-open-link";
                    link.textContent = "Open \u2192";
                    hintEl.appendChild(sep);
                    hintEl.appendChild(link);
                }
            }
            canvas.style.cursor = state.hoveredIndex >= 0 ? "pointer" : "default";
            canvas.setAttribute(
                "aria-label",
                "Academic Radar: " + item.title + ", " + item.subject + ", " + item.due_label + ". Press Enter to open."
            );
        }

        function getPalette() {
            var isDark = document.documentElement.getAttribute("data-theme") === "dark";
            if (isDark) {
                return {
                    edgeRgb: isAllCaughtUp ? "85, 168, 120" : "201, 164, 76",
                    ringStroke: isAllCaughtUp ? "rgba(85, 168, 120, 0.34)" : "rgba(201, 164, 76, 0.30)",
                    ringAlt: "rgba(245, 245, 245, 0.13)",
                    vertexFill: isAllCaughtUp ? "rgba(183, 228, 204, 0.9)" : "rgba(245, 232, 194, 0.92)",
                    overdue: "#E06374",
                    overdueHalo: "rgba(224, 99, 116, 0.34)",
                    gold: "#E2C374",
                    goldHalo: "rgba(226, 195, 116, 0.30)",
                    later: "rgba(245, 245, 245, 0.78)",
                    emerald: "#55A878",
                    connector: "rgba(226, 195, 116, 0.42)",
                    focusRing: "#F5F5F5",
                    glow: isAllCaughtUp ? "rgba(85, 168, 120, 0.22)" : "rgba(201, 164, 76, 0.18)"
                };
            }
            return {
                edgeRgb: isAllCaughtUp ? "38, 115, 77" : "145, 108, 24",
                ringStroke: isAllCaughtUp ? "rgba(38, 115, 77, 0.34)" : "rgba(179, 139, 50, 0.36)",
                ringAlt: "rgba(17, 17, 17, 0.13)",
                vertexFill: isAllCaughtUp ? "rgba(38, 115, 77, 0.88)" : "rgba(122, 92, 20, 0.9)",
                overdue: "#A51D35",
                overdueHalo: "rgba(165, 29, 53, 0.26)",
                gold: "#B38B32",
                goldHalo: "rgba(179, 139, 50, 0.26)",
                later: "rgba(17, 17, 17, 0.62)",
                emerald: "#26734D",
                connector: "rgba(179, 139, 50, 0.48)",
                focusRing: "#111111",
                glow: isAllCaughtUp ? "rgba(38, 115, 77, 0.20)" : "rgba(201, 164, 76, 0.22)"
            };
        }

        function nodeColor(item, pal) {
            if (item.state === "overdue") {
                return pal.overdue;
            }
            if (item.state === "due_today" || item.status === "In Progress") {
                return pal.gold;
            }
            if (item.state === "soon") {
                return pal.emerald;
            }
            return pal.later;
        }

        function resize() {
            var rect = canvas.getBoundingClientRect();
            var w = Math.max(108, Math.round(rect.width || 200));
            var h = Math.max(88, Math.round(rect.height || 140));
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
            var scale = Math.min(w, h) * 0.285;
            var fov = 3.4;
            var pal = getPalette();
            var activeIdx = getActiveIndex();

            ctx.clearRect(0, 0, w, h);

            // Soft central radial glow
            var grad = ctx.createRadialGradient(cx, cy, scale * 0.08, cx, cy, scale * 1.65);
            grad.addColorStop(0, pal.glow);
            grad.addColorStop(1, "rgba(0,0,0,0)");
            ctx.fillStyle = grad;
            ctx.fillRect(0, 0, w, h);

            // Subtle tilted holographic radar base platform & rotating sweep beam
            ctx.save();
            ctx.translate(cx, cy);
            ctx.scale(1, 0.36);
            var sweepAngle = state.orbitPhase * 1.4;
            var baseR = scale * 1.56;
            ctx.beginPath();
            ctx.arc(0, 0, baseR, 0, Math.PI * 2);
            ctx.strokeStyle = pal.ringStroke;
            ctx.lineWidth = 1.6;
            ctx.stroke();

            // Volumetric rotating sector sweep on tilted plane
            ctx.beginPath();
            ctx.moveTo(0, 0);
            ctx.arc(0, 0, baseR, sweepAngle - 0.72, sweepAngle);
            ctx.closePath();
            var beamGrad = ctx.createRadialGradient(0, 0, 2, 0, 0, baseR);
            beamGrad.addColorStop(0, "rgba(" + pal.edgeRgb + ", 0.05)");
            beamGrad.addColorStop(1, "rgba(" + pal.edgeRgb + ", 0.24)");
            ctx.fillStyle = beamGrad;
            ctx.fill();

            // Leading sweep edge
            ctx.beginPath();
            ctx.moveTo(0, 0);
            ctx.lineTo(Math.cos(sweepAngle) * baseR, Math.sin(sweepAngle) * baseR);
            ctx.strokeStyle = "rgba(" + pal.edgeRgb + ", 0.62)";
            ctx.lineWidth = 1.8;
            ctx.stroke();
            ctx.restore();

            // Subtle tilted orbital rings
            ctx.save();
            ctx.translate(cx, cy);
            ctx.rotate(-0.34 + state.parallaxX * 0.1);
            ctx.beginPath();
            ctx.ellipse(0, 0, scale * 1.42, scale * 0.48, 0, 0, Math.PI * 2);
            ctx.strokeStyle = pal.ringStroke;
            ctx.lineWidth = 1;
            ctx.stroke();

            ctx.rotate(0.88 - state.parallaxY * 0.08);
            ctx.beginPath();
            ctx.setLineDash([3, 4]);
            ctx.ellipse(0, 0, scale * 1.24, scale * 0.36, 0, 0, Math.PI * 2);
            ctx.strokeStyle = pal.ringAlt;
            ctx.lineWidth = 1;
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.restore();

            // Project icosahedron vertices
            var rx = state.rotX + state.parallaxY * 0.32;
            var ry = state.rotY + state.parallaxX * 0.32;
            var projected = shape.verts.map(function (v) {
                return project(rotatePoint(v, rx, ry), scale, fov, cx, cy);
            });

            // Draw depth-faded edges
            for (var i = 0; i < shape.edges.length; i++) {
                var a = projected[shape.edges[i][0]];
                var b = projected[shape.edges[i][1]];
                var avgZ = (a.z + b.z) * 0.5;
                var alpha = Math.max(0.15, Math.min(0.82, 0.46 + avgZ * 0.34));
                ctx.beginPath();
                ctx.moveTo(a.x, a.y);
                ctx.lineTo(b.x, b.y);
                ctx.strokeStyle = "rgba(" + pal.edgeRgb + ", " + alpha.toFixed(3) + ")";
                ctx.lineWidth = avgZ > 0 ? 1.15 : 0.7;
                ctx.stroke();
            }

            // Draw vertices
            for (var k = 0; k < projected.length; k++) {
                var pv = projected[k];
                var dotR = Math.max(1.15, 1.85 + pv.z * 0.7);
                var dotAlpha = Math.max(0.28, Math.min(0.95, 0.62 + pv.z * 0.34));
                ctx.save();
                ctx.globalAlpha = dotAlpha;
                ctx.beginPath();
                ctx.arc(pv.x, pv.y, dotR, 0, Math.PI * 2);
                ctx.fillStyle = pal.vertexFill;
                ctx.fill();
                ctx.restore();
            }

            // Compute real assignment node positions
            var projectedNodes = [];
            for (var n = 0; n < orbitNodes.length; n++) {
                var node = orbitNodes[n];
                var ang = node.angle + state.orbitPhase * node.speed;
                var rawPos = [
                    Math.cos(ang) * node.r,
                    Math.sin(ang) * node.r * 0.36,
                    Math.sin(ang) * node.r * 0.72
                ];
                var pos = project(rotatePoint(rawPos, node.tilt, 0.25), scale, fov, cx, cy);
                projectedNodes.push({
                    index: n,
                    x: pos.x,
                    y: pos.y,
                    z: pos.z,
                    radius: node.size * (0.86 + pos.z * 0.14),
                    node: node
                });
            }
            state.lastProjectedNodes = projectedNodes;

            // Subtle connector line from core to active blip
            if (activeIdx >= 0 && projectedNodes[activeIdx]) {
                var activePt = projectedNodes[activeIdx];
                ctx.save();
                ctx.beginPath();
                ctx.moveTo(cx, cy);
                ctx.lineTo(activePt.x, activePt.y);
                ctx.strokeStyle = activePt.node.data.state === "overdue" ? pal.overdueHalo : pal.connector;
                ctx.lineWidth = 1.25;
                ctx.setLineDash([3, 3]);
                ctx.stroke();
                ctx.setLineDash([]);
                ctx.restore();
            }

            // Draw real assignment blips sorted back-to-front
            projectedNodes
                .slice()
                .sort(function (u, v) { return u.z - v.z; })
                .forEach(function (pn) {
                    var item = pn.node.data;
                    var isActive = pn.index === activeIdx;
                    var fill = nodeColor(item, pal);

                    // Grounded holographic vertical tether & contact shadow for 3D depth
                    var baseY = cy + (pn.y - cy) * 0.36 + scale * 0.42;
                    if (pn.node.data.state === "overdue" || pn.node.data.state === "due_today" || isActive) {
                        ctx.save();
                        ctx.beginPath();
                        ctx.moveTo(pn.x, pn.y);
                        ctx.lineTo(pn.x, baseY);
                        ctx.strokeStyle = isActive ? pal.connector : "rgba(" + pal.edgeRgb + ", 0.22)";
                        ctx.lineWidth = 0.85;
                        ctx.stroke();
                        ctx.beginPath();
                        ctx.ellipse(pn.x, baseY, pn.radius * 1.15, pn.radius * 0.42, 0, 0, Math.PI * 2);
                        ctx.fillStyle = "rgba(" + pal.edgeRgb + ", 0.22)";
                        ctx.fill();
                        ctx.restore();
                    }

                    // Soft pulsing halo for overdue or active node
                    if (item.state === "overdue" || item.state === "due_today") {
                        var pulse = shouldAnimate()
                            ? (0.5 + 0.5 * Math.sin(state.pulsePhase + pn.index * 1.1))
                            : 0.5;
                        ctx.beginPath();
                        ctx.arc(pn.x, pn.y, pn.radius + 3.2 + pulse * 3.0, 0, Math.PI * 2);
                        ctx.fillStyle = item.state === "overdue" ? pal.overdueHalo : pal.goldHalo;
                        ctx.fill();
                    }

                    ctx.save();
                    ctx.globalAlpha = isActive ? 1 : Math.max(0.55, Math.min(0.98, 0.78 + pn.z * 0.22));
                    ctx.beginPath();
                    ctx.arc(pn.x, pn.y, isActive ? pn.radius + 1.4 : pn.radius, 0, Math.PI * 2);
                    ctx.fillStyle = fill;
                    ctx.fill();
                    ctx.restore();

                    if (isActive) {
                        ctx.beginPath();
                        ctx.arc(pn.x, pn.y, pn.radius + 4.4, 0, Math.PI * 2);
                        ctx.strokeStyle = pal.focusRing;
                        ctx.lineWidth = 1.4;
                        ctx.stroke();
                    }
                });
        }

        function findNearestNode(clientX, clientY, maxDist) {
            if (!state.lastProjectedNodes.length) {
                return -1;
            }
            var rect = canvas.getBoundingClientRect();
            var px = clientX - rect.left;
            var py = clientY - rect.top;
            var bestIdx = -1;
            var bestDist = maxDist;
            state.lastProjectedNodes.forEach(function (pn) {
                var dx = pn.x - px;
                var dy = pn.y - py;
                var d = Math.sqrt(dx * dx + dy * dy);
                if (d < bestDist) {
                    bestDist = d;
                    bestIdx = pn.index;
                }
            });
            return bestIdx;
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
            var pausedForInspect = state.hoveredIndex >= 0 || state.selectedIndex >= 0;
            state.rotY += pausedForInspect ? 0.0012 : 0.0048;
            state.rotX += pausedForInspect ? 0.0005 : 0.0018;
            state.orbitPhase += pausedForInspect ? 0.0 : 0.011;
            state.pulsePhase += 0.05;
            state.parallaxX += (state.targetParallaxX - state.parallaxX) * 0.08;
            state.parallaxY += (state.targetParallaxY - state.parallaxY) * 0.08;
            drawFrame();
            state.rafId = window.requestAnimationFrame(tick);
        }

        function startOrPause() {
            stopLoop();
            syncMotionUI();
            drawFrame();
            if (shouldAnimate() && !document.hidden) {
                state.rafId = window.requestAnimationFrame(tick);
            }
        }

        // Pointer hover/parallax on desktop
        canvas.addEventListener("pointermove", function (ev) {
            var rect = canvas.getBoundingClientRect();
            if (rect.width && rect.height) {
                state.targetParallaxX = ((ev.clientX - rect.left) / rect.width - 0.5) * 1.25;
                state.targetParallaxY = ((ev.clientY - rect.top) / rect.height - 0.5) * 1.25;
            }
            if (ev.pointerType === "mouse") {
                var hit = findNearestNode(ev.clientX, ev.clientY, 18);
                if (hit !== state.hoveredIndex) {
                    state.hoveredIndex = hit;
                    updateReadout();
                    if (!shouldAnimate()) {
                        drawFrame();
                    }
                }
            }
        });

        canvas.addEventListener("pointerleave", function () {
            state.targetParallaxX = 0;
            state.targetParallaxY = 0;
            if (state.hoveredIndex !== -1) {
                state.hoveredIndex = -1;
                updateReadout();
                if (!shouldAnimate()) {
                    drawFrame();
                }
            }
        });

        // Click / tap blip interaction
        canvas.addEventListener("pointerdown", function (ev) {
            if (!orbitNodes.length) {
                return;
            }
            var hitRadius = ev.pointerType === "touch" ? 28 : 20;
            var hit = findNearestNode(ev.clientX, ev.clientY, hitRadius);
            if (hit < 0) {
                if (state.selectedIndex !== -1) {
                    state.selectedIndex = -1;
                    updateReadout();
                    drawFrame();
                }
                return;
            }
            var item = orbitNodes[hit].data;
            if (ev.pointerType === "touch") {
                // First tap previews the assignment, second tap opens it
                if (state.selectedIndex === hit && item.url) {
                    window.location.href = item.url;
                } else {
                    state.selectedIndex = hit;
                    updateReadout();
                    drawFrame();
                }
            } else if (item.url) {
                window.location.href = item.url;
            }
        });

        // Keyboard inspection & navigation
        canvas.addEventListener("keydown", function (ev) {
            if (!orbitNodes.length) {
                return;
            }
            if (ev.key === "ArrowRight" || ev.key === "ArrowDown") {
                ev.preventDefault();
                state.selectedIndex = (state.selectedIndex + 1) % orbitNodes.length;
                updateReadout();
                drawFrame();
            } else if (ev.key === "ArrowLeft" || ev.key === "ArrowUp") {
                ev.preventDefault();
                state.selectedIndex = state.selectedIndex <= 0
                    ? orbitNodes.length - 1
                    : state.selectedIndex - 1;
                updateReadout();
                drawFrame();
            } else if (ev.key === "Escape") {
                state.selectedIndex = -1;
                updateReadout();
                drawFrame();
            } else if (ev.key === "Enter" || ev.key === " ") {
                var active = getActiveIndex();
                if (active >= 0 && orbitNodes[active].data.url) {
                    ev.preventDefault();
                    window.location.href = orbitNodes[active].data.url;
                }
            }
        });

        document.addEventListener("click", function (ev) {
            if (stage && !stage.contains(ev.target) && state.selectedIndex !== -1) {
                state.selectedIndex = -1;
                updateReadout();
                drawFrame();
            }
        });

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
        updateReadout();
        startOrPause();

        return startOrPause;
    }

    document.addEventListener("DOMContentLoaded", function () {
        syncMotionUI();
        var canvases = document.querySelectorAll("[data-ambient-3d]");
        canvases.forEach(function (canvas) {
            initAmbient3D(canvas);
        });
    });
})();
