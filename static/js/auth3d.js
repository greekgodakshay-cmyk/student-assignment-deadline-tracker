/**
 * Precision Procedural 3D Digital Identity Scanner (Zero Dependencies, 100% Offline)
 *
 * Renders a floating dimensional identity shield surrounded by 3 concentric
 * brushed-gold gimbaled metallic rings, a volumetric horizontal scanning plane,
 * orbital depth-sorted micro-particles, and subtle directional lighting on a
 * crisp high-DPI HTML5 <canvas>.
 *
 * States (purely visual — never captures or visualizes password characters):
 *   - idle     : Slow, elegant floating & multi-axis rotation
 *   - email    : Turns gently toward the user; active scanning plane
 *   - password : Protective rings counter-rotate and lock around the shield core
 *   - scanning : Controlled verification sweep while real auth POST runs
 *   - error    : Restrained amber/crimson pulse before returning to idle
 *   - success  : Soft confirmation ring alignment & gold-emerald pulse (only after server confirmation)
 */
(function () {
    "use strict";

    function clamp(v, lo, hi) {
        return v < lo ? lo : (v > hi ? hi : v);
    }

    function lerp(a, b, t) {
        return a + (b - a) * t;
    }

    function isReducedMotion() {
        try {
            return !!(
                window.matchMedia &&
                window.matchMedia("(prefers-reduced-motion: reduce)").matches
            );
        } catch (e) {
            return false;
        }
    }

    // 3D rotation helper (X -> Y -> Z Euler)
    function rot3(x, y, z, rx, ry, rz) {
        // Rotate X
        var cx = Math.cos(rx), sx = Math.sin(rx);
        var y1 = y * cx - z * sx;
        var z1 = y * sx + z * cx;
        var x1 = x;
        // Rotate Y
        var cy = Math.cos(ry), sy = Math.sin(ry);
        var x2 = x1 * cy + z1 * sy;
        var z2 = -x1 * sy + z1 * cy;
        var y2 = y1;
        // Rotate Z
        if (rz) {
            var cz = Math.cos(rz), sz = Math.sin(rz);
            return [x2 * cz - y2 * sz, x2 * sz + y2 * cz, z2];
        }
        return [x2, y2, z2];
    }

    // Build deterministic fine orbital dust particles
    function createParticles(count) {
        var pts = [];
        for (var i = 0; i < count; i++) {
            var phi = Math.acos(1 - 2 * ((i + 0.5) / count));
            var theta = Math.PI * (1 + Math.sqrt(5)) * i;
            var r = 1.18 + (i % 5) * 0.14;
            pts.push({
                x: r * Math.sin(phi) * Math.cos(theta),
                y: r * Math.cos(phi) * 0.82,
                z: r * Math.sin(phi) * Math.sin(theta),
                size: 0.9 + (i % 3) * 0.45,
                phase: i * 0.71,
                speed: (i % 2 === 0 ? 1 : -1) * (0.14 + (i % 4) * 0.05)
            });
        }
        return pts;
    }

    // Procedural hexagonal identity shield vertices (double-layered front + back bevel)
    function createShieldGeometry() {
        var front = [
            [ 0.00, -0.76,  0.14],
            [ 0.54, -0.44,  0.14],
            [ 0.50,  0.22,  0.14],
            [ 0.00,  0.74,  0.14],
            [-0.50,  0.22,  0.14],
            [-0.54, -0.44,  0.14]
        ];
        var back = front.map(function (v) {
            return [v[0] * 0.92, v[1] * 0.92, -0.14];
        });
        var inner = front.map(function (v) {
            return [v[0] * 0.56, v[1] * 0.56, 0.17];
        });
        return { front: front, back: back, inner: inner };
    }

    function initAuthScanner(stage) {
        var canvas = stage.querySelector("[data-auth-scanner-canvas]");
        var statusEl = stage.querySelector("[data-scanner-status]");
        var form = document.querySelector('form[data-validate="login"], form[data-validate="register"]');
        if (!canvas || !canvas.getContext) {
            return;
        }
        var ctx = canvas.getContext("2d");
        if (!ctx) {
            return;
        }

        // Remove CSS fallback class once Canvas 3D engine activates cleanly
        stage.classList.add("is-3d-active");

        var shield = createShieldGeometry();
        var particles = createParticles(28);
        var errEl = document.querySelector(".flash-error");
        var errText = errEl ? (errEl.textContent || "").toLowerCase() : "";
        var hasFlashError = !!errEl && /invalid|wrong|locked|disabled|blocked|not allowed|match|required|exists|syntax|rejected/.test(errText);

        var state = {
            mode: hasFlashError ? "error" : "idle",
            modeTimer: hasFlashError ? 2.6 : 0,
            time: 0,
            lastTs: 0,
            rafId: null,
            visible: true,
            width: 300,
            height: 300,
            dpr: 1,
            pointerX: 0,
            pointerY: 0,
            smoothPX: 0,
            smoothPY: 0,
            // Dynamic ring angles & target tilt offsets
            ringAngles: [
                { rx: 1.05, ry: 0.25, rz: 0.0, tRx: 1.05, tRy: 0.25 },
                { rx: 0.55, ry: 1.15, rz: 0.4, tRx: 0.55, tRy: 1.15 },
                { rx: -0.78, ry: 0.65, rz: -0.25, tRx: -0.78, tRy: 0.65 }
            ],
            scanY: -1,
            scanIntensity: 0.35,
            targetScanIntensity: 0.35,
            shieldScale: 1,
            pulseRing: 0
        };

        var STATUS_COPY = {
            idle: "Encrypted Local Channel",
            email: "Aligning Identity Plane",
            password: "Protective Rings Engaged",
            scanning: "Verifying Credentials…",
            error: "Verification Rejected · Retry",
            success: "Identity Confirmed"
        };

        function setMode(nextMode) {
            state.mode = nextMode;
            stage.setAttribute("data-scanner-state", nextMode);
            if (statusEl) {
                statusEl.textContent = STATUS_COPY[nextMode] || STATUS_COPY.idle;
            }
            if (nextMode === "error") {
                state.modeTimer = 2.8;
                state.pulseRing = 1.0;
            } else if (nextMode === "success") {
                state.pulseRing = 1.0;
            }
        }

        function resize() {
            var rect = canvas.getBoundingClientRect();
            var w = Math.max(200, Math.round(rect.width || 280));
            var h = Math.max(200, Math.round(rect.height || 280));
            var dpr = Math.min(window.devicePixelRatio || 1, 2);
            state.width = w;
            state.height = h;
            state.dpr = dpr;
            canvas.width = Math.round(w * dpr);
            canvas.height = Math.round(h * dpr);
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        }

        function getPalette() {
            if (state.mode === "error") {
                return {
                    goldPrimary: "212, 90, 105",
                    goldBright: "240, 148, 158",
                    goldDeep: "145, 32, 48",
                    glow: "rgba(185, 58, 74, 0.24)",
                    scan: "rgba(224, 99, 116, 0.75)",
                    glassFill: "rgba(48, 18, 22, 0.56)",
                    glassEdge: "rgba(224, 99, 116, 0.62)",
                    particle: "235, 130, 142"
                };
            }
            if (state.mode === "success") {
                return {
                    goldPrimary: "85, 168, 120",
                    goldBright: "178, 232, 200",
                    goldDeep: "38, 115, 77",
                    glow: "rgba(85, 168, 120, 0.28)",
                    scan: "rgba(130, 214, 166, 0.85)",
                    glassFill: "rgba(16, 42, 30, 0.58)",
                    glassEdge: "rgba(130, 214, 166, 0.72)",
                    particle: "164, 224, 190"
                };
            }
            if (state.mode === "password") {
                return {
                    goldPrimary: "218, 182, 92",
                    goldBright: "252, 238, 194",
                    goldDeep: "142, 106, 30",
                    glow: "rgba(201, 164, 76, 0.30)",
                    scan: "rgba(235, 206, 128, 0.78)",
                    glassFill: "rgba(24, 22, 16, 0.68)",
                    glassEdge: "rgba(236, 206, 128, 0.72)",
                    particle: "242, 218, 148"
                };
            }
            return {
                goldPrimary: "201, 164, 76",
                goldBright: "246, 229, 178",
                goldDeep: "126, 94, 24",
                glow: "rgba(201, 164, 76, 0.20)",
                scan: "rgba(226, 195, 116, 0.68)",
                glassFill: "rgba(18, 18, 20, 0.58)",
                glassEdge: "rgba(226, 195, 116, 0.55)",
                particle: "230, 205, 138"
            };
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

        // Draw a metallic 3D gimbal ring split into depth-sorted segments (back vs front pass)
        function drawRingPass(radius, rx, ry, rz, thickness, pal, pass, scale, fov, cx, cy, dashed) {
            var segs = 72;
            for (var i = 0; i < segs; i++) {
                if (dashed && i % 3 === 2) continue;
                var a0 = (i / segs) * Math.PI * 2;
                var a1 = ((i + 1.05) / segs) * Math.PI * 2;
                var p0 = rot3(Math.cos(a0) * radius, Math.sin(a0) * radius, 0, rx, ry, rz);
                var p1 = rot3(Math.cos(a1) * radius, Math.sin(a1) * radius, 0, rx, ry, rz);
                var midZ = (p0[2] + p1[2]) * 0.5;
                if (pass === "back" && midZ > 0) continue;
                if (pass === "front" && midZ <= 0) continue;

                var q0 = project(p0, scale, fov, cx, cy);
                var q1 = project(p1, scale, fov, cx, cy);

                // Specular highlight where ring faces upper-left key light
                var light = clamp(((-p0[1] * 0.65 - p0[0] * 0.45 + p0[2] * 0.65) / radius + 1) * 0.5, 0, 1);
                var depthAlpha = pass === "front"
                    ? lerp(0.55, 0.98, clamp(midZ / radius, 0, 1))
                    : lerp(0.14, 0.42, clamp(1 + midZ / radius, 0, 1));
                var rgb = light > 0.72 ? pal.goldBright : (light > 0.35 ? pal.goldPrimary : pal.goldDeep);

                ctx.beginPath();
                ctx.moveTo(q0.x, q0.y);
                ctx.lineTo(q1.x, q1.y);
                ctx.strokeStyle = "rgba(" + rgb + ", " + depthAlpha.toFixed(3) + ")";
                ctx.lineWidth = thickness * (pass === "front" ? lerp(0.85, 1.35, light) : 0.72);
                ctx.lineCap = "round";
                ctx.stroke();

                // Precision tick marks on outer ring
                if (radius > 1.2 && i % 9 === 0 && pass === "front") {
                    var outerP = rot3(Math.cos(a0) * (radius + 0.085), Math.sin(a0) * (radius + 0.085), 0, rx, ry, rz);
                    var qo = project(outerP, scale, fov, cx, cy);
                    ctx.beginPath();
                    ctx.moveTo(q0.x, q0.y);
                    ctx.lineTo(qo.x, qo.y);
                    ctx.strokeStyle = "rgba(" + pal.goldBright + ", " + (depthAlpha * 0.85).toFixed(3) + ")";
                    ctx.lineWidth = 1.3;
                    ctx.stroke();
                }
            }
        }

        function drawShield(rx, ry, pal, scale, fov, cx, cy, floatY) {
            var s = state.shieldScale;
            var frontPts = shield.front.map(function (v) {
                var r = rot3(v[0] * s, v[1] * s + floatY, v[2] * s, rx, ry, 0);
                return project(r, scale, fov, cx, cy);
            });
            var backPts = shield.back.map(function (v) {
                var r = rot3(v[0] * s, v[1] * s + floatY, v[2] * s, rx, ry, 0);
                return project(r, scale, fov, cx, cy);
            });
            var innerPts = shield.inner.map(function (v) {
                var r = rot3(v[0] * s, v[1] * s + floatY, v[2] * s, rx, ry, 0);
                return project(r, scale, fov, cx, cy);
            });

            // Back smoked-glass facet
            ctx.beginPath();
            backPts.forEach(function (p, i) { if (i === 0) ctx.moveTo(p.x, p.y); else ctx.lineTo(p.x, p.y); });
            ctx.closePath();
            ctx.fillStyle = "rgba(10, 10, 12, 0.45)";
            ctx.fill();
            ctx.strokeStyle = "rgba(" + pal.goldDeep + ", 0.55)";
            ctx.lineWidth = 1;
            ctx.stroke();

            // Side bevel struts connecting front & back shield plates
            for (var i = 0; i < frontPts.length; i++) {
                ctx.beginPath();
                ctx.moveTo(frontPts[i].x, frontPts[i].y);
                ctx.lineTo(backPts[i].x, backPts[i].y);
                ctx.strokeStyle = "rgba(" + pal.goldPrimary + ", 0.42)";
                ctx.lineWidth = 1;
                ctx.stroke();
            }

            // Front translucent smoked-glass shield with directional sheen
            var grad = ctx.createLinearGradient(cx - scale * 0.55, cy - scale * 0.75, cx + scale * 0.55, cy + scale * 0.75);
            grad.addColorStop(0, "rgba(255, 248, 224, 0.14)");
            grad.addColorStop(0.35, pal.glassFill);
            grad.addColorStop(1, "rgba(8, 8, 10, 0.78)");

            ctx.beginPath();
            frontPts.forEach(function (p, idx) { if (idx === 0) ctx.moveTo(p.x, p.y); else ctx.lineTo(p.x, p.y); });
            ctx.closePath();
            ctx.fillStyle = grad;
            ctx.fill();
            ctx.strokeStyle = pal.glassEdge;
            ctx.lineWidth = 1.6;
            ctx.stroke();

            // Inner precision etched hexagon frame
            ctx.beginPath();
            innerPts.forEach(function (p, idx) { if (idx === 0) ctx.moveTo(p.x, p.y); else ctx.lineTo(p.x, p.y); });
            ctx.closePath();
            ctx.strokeStyle = "rgba(" + pal.goldBright + ", 0.36)";
            ctx.lineWidth = 1;
            ctx.stroke();

            // Central keyhole / digital credential glyph (abstract, never claims biometrics)
            var core = project(rot3(0, floatY - 0.04, 0.21 * s, rx, ry, 0), scale, fov, cx, cy);
            var haloR = scale * 0.16 * s;
            var coreGrad = ctx.createRadialGradient(core.x, core.y, 1, core.x, core.y, haloR * 1.9);
            coreGrad.addColorStop(0, "rgba(" + pal.goldBright + ", 0.75)");
            coreGrad.addColorStop(0.45, "rgba(" + pal.goldPrimary + ", 0.22)");
            coreGrad.addColorStop(1, "rgba(0,0,0,0)");
            ctx.fillStyle = coreGrad;
            ctx.beginPath();
            ctx.arc(core.x, core.y, haloR * 1.9, 0, Math.PI * 2);
            ctx.fill();

            ctx.beginPath();
            ctx.arc(core.x, core.y, haloR * 0.56, 0, Math.PI * 2);
            ctx.strokeStyle = "rgba(" + pal.goldBright + ", 0.92)";
            ctx.lineWidth = 1.8;
            ctx.stroke();

            // Subtle crosshairs / precision reticle
            ctx.beginPath();
            ctx.moveTo(core.x - haloR * 1.05, core.y);
            ctx.lineTo(core.x - haloR * 0.70, core.y);
            ctx.moveTo(core.x + haloR * 0.70, core.y);
            ctx.lineTo(core.x + haloR * 1.05, core.y);
            ctx.moveTo(core.x, core.y - haloR * 1.05);
            ctx.lineTo(core.x, core.y - haloR * 0.70);
            ctx.moveTo(core.x, core.y + haloR * 0.70);
            ctx.lineTo(core.x, core.y + haloR * 1.05);
            ctx.strokeStyle = "rgba(" + pal.goldBright + ", 0.7)";
            ctx.lineWidth = 1.2;
            ctx.stroke();
        }

        function drawScanPlane(pal, scale, fov, cx, cy, rx, ry) {
            if (state.scanIntensity < 0.05) return;
            var yVal = state.scanY * 0.85;
            var halfW = 0.78;
            var corners = [
                [-halfW, yVal, -0.35],
                [ halfW, yVal, -0.35],
                [ halfW, yVal,  0.35],
                [-halfW, yVal,  0.35]
            ].map(function (v) { return project(rot3(v[0], v[1], v[2], rx * 0.5, ry * 0.65, 0), scale, fov, cx, cy); });

            ctx.save();
            ctx.beginPath();
            corners.forEach(function (p, i) { if (i === 0) ctx.moveTo(p.x, p.y); else ctx.lineTo(p.x, p.y); });
            ctx.closePath();
            ctx.fillStyle = "rgba(" + pal.goldPrimary + ", " + (0.09 * state.scanIntensity).toFixed(3) + ")";
            ctx.fill();
            ctx.strokeStyle = pal.scan;
            ctx.globalAlpha = state.scanIntensity;
            ctx.lineWidth = 1.6;
            ctx.stroke();
            ctx.restore();
        }

        function drawFrame() {
            var w = state.width, h = state.height;
            var cx = w * 0.5, cy = h * 0.5;
            var scale = Math.min(w, h) * 0.305;
            var fov = 3.9;
            var pal = getPalette();
            var floatY = Math.sin(state.time * 1.15) * 0.055;
            var shieldRx = state.smoothPY * 0.22 + Math.sin(state.time * 0.55) * 0.06;
            var shieldRy = state.smoothPX * 0.32 + Math.sin(state.time * 0.42) * 0.16;

            ctx.clearRect(0, 0, w, h);

            // Volumetric radial ambient glow behind the 3D object
            var bgGlow = ctx.createRadialGradient(cx, cy, scale * 0.1, cx, cy, scale * 1.62);
            bgGlow.addColorStop(0, pal.glow);
            bgGlow.addColorStop(0.55, "rgba(201, 164, 76, 0.04)");
            bgGlow.addColorStop(1, "rgba(0, 0, 0, 0)");
            ctx.fillStyle = bgGlow;
            ctx.fillRect(0, 0, w, h);

            // Pulse ring on error or success confirmation
            if (state.pulseRing > 0.01) {
                var pRad = scale * (0.95 + (1 - state.pulseRing) * 0.72);
                ctx.beginPath();
                ctx.arc(cx, cy, pRad, 0, Math.PI * 2);
                ctx.strokeStyle = pal.scan;
                ctx.globalAlpha = state.pulseRing * 0.65;
                ctx.lineWidth = 2.4 * state.pulseRing;
                ctx.stroke();
                ctx.globalAlpha = 1;
            }

            // Projected orbital micro-particles split back/front
            var projParticles = particles.map(function (pt) {
                var ang = state.time * pt.speed + pt.phase;
                var rxp = pt.x * Math.cos(ang) - pt.z * Math.sin(ang);
                var rzp = pt.x * Math.sin(ang) + pt.z * Math.cos(ang);
                var p3 = rot3(rxp, pt.y + Math.sin(ang * 1.4) * 0.08, rzp, state.smoothPY * 0.12, state.smoothPX * 0.18, 0);
                var proj = project(p3, scale, fov, cx, cy);
                return { x: proj.x, y: proj.y, z: proj.z, size: pt.size * proj.factor, tw: 0.45 + 0.55 * Math.sin(state.time * 2 + pt.phase) };
            });

            // BACK PASS: particles behind core + back arcs of 3 rings
            projParticles.forEach(function (pp) {
                if (pp.z <= 0) {
                    ctx.beginPath();
                    ctx.arc(pp.x, pp.y, pp.size, 0, Math.PI * 2);
                    ctx.fillStyle = "rgba(" + pal.particle + ", " + (0.28 * pp.tw).toFixed(3) + ")";
                    ctx.fill();
                }
            });

            var r0 = state.ringAngles[0], r1 = state.ringAngles[1], r2 = state.ringAngles[2];
            drawRingPass(1.32, r0.rx + state.smoothPY * 0.12, r0.ry + state.smoothPX * 0.16, r0.rz, 2.2, pal, "back", scale, fov, cx, cy, false);
            drawRingPass(1.12, r1.rx + state.smoothPY * 0.18, r1.ry + state.smoothPX * 0.14, r1.rz, 1.8, pal, "back", scale, fov, cx, cy, true);
            drawRingPass(0.92, r2.rx + state.smoothPY * 0.15, r2.ry + state.smoothPX * 0.22, r2.rz, 1.5, pal, "back", scale, fov, cx, cy, false);

            // CENTERPIECE: Layered smoked-glass 3D identity shield
            drawShield(shieldRx, shieldRy, pal, scale, fov, cx, cy, floatY);

            // Volumetric horizontal scanning plane sweeping across shield
            drawScanPlane(pal, scale, fov, cx, cy, shieldRx, shieldRy);

            // FRONT PASS: front arcs of 3 rings + foreground particles
            drawRingPass(0.92, r2.rx + state.smoothPY * 0.15, r2.ry + state.smoothPX * 0.22, r2.rz, 1.6, pal, "front", scale, fov, cx, cy, false);
            drawRingPass(1.12, r1.rx + state.smoothPY * 0.18, r1.ry + state.smoothPX * 0.14, r1.rz, 2.0, pal, "front", scale, fov, cx, cy, true);
            drawRingPass(1.32, r0.rx + state.smoothPY * 0.12, r0.ry + state.smoothPX * 0.16, r0.rz, 2.5, pal, "front", scale, fov, cx, cy, false);

            projParticles.forEach(function (pp) {
                if (pp.z > 0) {
                    ctx.beginPath();
                    ctx.arc(pp.x, pp.y, pp.size * 1.15, 0, Math.PI * 2);
                    ctx.fillStyle = "rgba(" + pal.particle + ", " + (0.68 * pp.tw).toFixed(3) + ")";
                    ctx.fill();
                }
            });
        }

        function tick(ts) {
            state.rafId = null;
            if (!state.visible || document.hidden) return;
            var dt = state.lastTs ? Math.min(0.05, (ts - state.lastTs) / 1000) : 0.016;
            state.lastTs = ts;

            var reduced = isReducedMotion();
            var speedMult = reduced ? 0.15 : 1.0;

            state.time += dt * speedMult;
            state.smoothPX = lerp(state.smoothPX, state.pointerX, dt * 4.5);
            state.smoothPY = lerp(state.smoothPY, state.pointerY, dt * 4.5);

            if (state.mode === "error" && state.modeTimer > 0) {
                state.modeTimer -= dt;
                if (state.modeTimer <= 0) {
                    setMode("idle");
                }
            }
            if (state.pulseRing > 0) {
                state.pulseRing = Math.max(0, state.pulseRing - dt * 1.3);
            }

            // State-driven orbital speeds & protective alignment
            var r0 = state.ringAngles[0], r1 = state.ringAngles[1], r2 = state.ringAngles[2];
            if (state.mode === "password") {
                // Protective alignment: gently tighten rings around core
                r0.rx = lerp(r0.rx, 0.25, dt * 3.2);
                r0.ry += dt * 0.65 * speedMult;
                r1.rx = lerp(r1.rx, 1.32, dt * 3.2);
                r1.ry -= dt * 0.85 * speedMult;
                r2.rx = lerp(r2.rx, -0.78, dt * 3.2);
                r2.rz += dt * 0.9 * speedMult;
                state.targetScanIntensity = 0.25;
                state.shieldScale = lerp(state.shieldScale, 0.96, dt * 4);
            } else if (state.mode === "scanning") {
                r0.ry += dt * 1.9 * speedMult;
                r1.rx += dt * 1.5 * speedMult;
                r2.rz -= dt * 2.1 * speedMult;
                state.targetScanIntensity = 0.95;
                state.scanY = Math.sin(state.time * 4.8);
                state.shieldScale = lerp(state.shieldScale, 1.03, dt * 4);
            } else if (state.mode === "email") {
                r0.ry += dt * 0.62 * speedMult;
                r1.rz -= dt * 0.48 * speedMult;
                r2.rx += dt * 0.35 * speedMult;
                state.targetScanIntensity = 0.68;
                state.scanY = Math.sin(state.time * 2.3);
                state.shieldScale = lerp(state.shieldScale, 1.02, dt * 3);
            } else {
                r0.rx = lerp(r0.rx, 1.05 + Math.sin(state.time * 0.4) * 0.08, dt * 1.5);
                r0.ry += dt * 0.28 * speedMult;
                r1.ry -= dt * 0.36 * speedMult;
                r1.rz += dt * 0.14 * speedMult;
                r2.rx += dt * 0.22 * speedMult;
                state.targetScanIntensity = 0.35;
                state.scanY = Math.sin(state.time * 1.25);
                state.shieldScale = lerp(state.shieldScale, 1.0, dt * 2.5);
            }
            state.scanIntensity = lerp(state.scanIntensity, state.targetScanIntensity, dt * 5);

            drawFrame();
            state.rafId = window.requestAnimationFrame(tick);
        }

        function start() {
            if (state.rafId !== null || !state.visible || document.hidden) return;
            state.lastTs = 0;
            state.rafId = window.requestAnimationFrame(tick);
        }

        function stop() {
            if (state.rafId !== null) {
                window.cancelAnimationFrame(state.rafId);
                state.rafId = null;
            }
        }

        // Gentle pointer tracking across the auth shell
        var authShell = stage.closest(".auth-shell") || stage;
        authShell.addEventListener("pointermove", function (ev) {
            var rect = authShell.getBoundingClientRect();
            if (!rect.width || !rect.height) return;
            state.pointerX = clamp(((ev.clientX - rect.left) / rect.width - 0.5) * 2, -1, 1);
            state.pointerY = clamp(((ev.clientY - rect.top) / rect.height - 0.5) * 2, -1, 1);
        });
        authShell.addEventListener("pointerleave", function () {
            state.pointerX = 0;
            state.pointerY = 0;
        });

        // Wire pure visual reactions to login/register form focus & submit (never reads password!)
        if (form) {
            var emailInput = form.querySelector('input[type="email"]');
            var pwInputs = form.querySelectorAll('input[type="password"]');
            if (emailInput) {
                emailInput.addEventListener("focus", function () { setMode("email"); });
                emailInput.addEventListener("blur", function () {
                    window.setTimeout(function () {
                        if (state.mode === "email") setMode("idle");
                    }, 120);
                });
            }
            pwInputs.forEach(function (inp) {
                inp.addEventListener("focus", function () { setMode("password"); });
                inp.addEventListener("blur", function () {
                    window.setTimeout(function () {
                        if (state.mode === "password") setMode("idle");
                    }, 120);
                });
            });
            form.addEventListener("submit", function (ev) {
                if (!ev.defaultPrevented) {
                    setMode("scanning");
                }
            });
        }

        // Pause automatically when hidden or offscreen
        document.addEventListener("visibilitychange", function () {
            if (document.hidden) stop();
            else start();
        });
        if ("IntersectionObserver" in window) {
            var io = new IntersectionObserver(function (entries) {
                state.visible = entries[0] ? entries[0].isIntersecting : true;
                if (state.visible) start();
                else stop();
            }, { threshold: 0.05 });
            io.observe(stage);
        }
        window.addEventListener("resize", function () {
            resize();
            drawFrame();
        });

        setMode(state.mode);
        resize();
        drawFrame();
        start();
    }

    document.addEventListener("DOMContentLoaded", function () {
        document.querySelectorAll("[data-auth-scanner]").forEach(initAuthScanner);
    });
})();
