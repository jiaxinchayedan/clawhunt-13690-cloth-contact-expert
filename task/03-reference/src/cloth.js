/* cloth.js — 质点—弹簧布料：网格、固定步长推进、撕裂、静止判定、相机与网格绘制。
 * 零构建、零外链；通过全局命名空间 CLOTH 暴露。实现全部自写，不引第三方运行时库。 */
(function (root) {
  'use strict';
  var CLOTH = root.CLOTH = root.CLOTH || {};

  var C = CLOTH.CONST = {
    G: 9.81,            // m/s^2
    DT: 1 / 600,        // s，固定步长
    DROP: 0.2,          // m，布料中心到支撑顶面的初始间距
    SHEAR: 0.5,         // 剪切弹簧刚度 = SHEAR × 经纬弹簧刚度
    DRAG: 20,           // 1/s，首次接触后开启的全局粘性阻尼
    MU: 0.6,            // 布料对球面的摩擦系数（位置级）
    CONTACT_TOL: 1e-6,  // m，接触判定的贴面容差
    Y_OUT: -1.6,        // m，脱落质点落到此高度以下即停止积分
    REST_SPEED: 2e-3,   // m/s，静止判定的速度上限
    REST_STEPS: 90,     // 连续满足速度上限的步数
    TEAR_LIMIT: 12,     // 单次运行最多断开的弹簧数
    MAX_STEPS: 6000,    // 步数上限（防止异常参数下无限运行）
    K_MIN: 3000,        // N/m，刚度滑块下限
    K_MAX: 64000,       // N/m，刚度滑块上限
    R_MIN: 0,           // m
    R_MAX: 0.2,         // m
    R_STEP: 0.005       // m
  };
  var DT = C.DT;
  var HDT = 0.5 * DT;
  var SQRT2 = Math.sqrt(2);

  /* ---------- 网格与状态 ---------- */

  CLOTH.create = function (p) {
    var nx = p.nx | 0, ny = p.ny | 0, N = nx * ny;
    var L0 = +p.restLen, k = +p.stiffness, R = +p.ballRadius, tear = +p.tearStrain;
    var mode = R > 0 ? 'ball' : 'clamp';
    var y0 = (mode === 'ball' ? R : 0) + C.DROP;
    var w = (nx - 1) * L0, d = (ny - 1) * L0;
    var pos = new Float64Array(3 * N), vel = new Float64Array(3 * N);
    var acc = new Float64Array(3 * N), pstart = new Float64Array(3 * N);
    var fixed = new Uint8Array(N), contact = new Uint8Array(N);
    var attached = new Uint8Array(N), gone = new Uint8Array(N);
    var i, j, id, o;
    for (j = 0; j < ny; j++) {
      for (i = 0; i < nx; i++) {
        id = j * nx + i;
        o = 3 * id;
        pos[o] = -w / 2 + i * L0;
        pos[o + 1] = y0;
        pos[o + 2] = -d / 2 + j * L0;
        pstart[o] = pos[o];
        pstart[o + 1] = pos[o + 1];
        pstart[o + 2] = pos[o + 2];
        if (mode === 'clamp' && (i === 0 || i === nx - 1)) fixed[id] = 1;
        attached[id] = 1;
      }
    }
    var si = [], sj = [], sl = [], sk = [];
    var sh = new Int32Array(N).fill(-1), sv = new Int32Array(N).fill(-1);
    var s1 = new Int32Array(N).fill(-1), s2 = new Int32Array(N).fill(-1);
    function add(a, b, l0, kk) {
      si.push(a); sj.push(b); sl.push(l0); sk.push(kk);
      return si.length - 1;
    }
    for (j = 0; j < ny; j++) {
      for (i = 0; i < nx; i++) {
        id = j * nx + i;
        if (i + 1 < nx) sh[id] = add(id, id + 1, L0, k);
        if (j + 1 < ny) sv[id] = add(id, id + nx, L0, k);
        if (i + 1 < nx && j + 1 < ny) {
          s1[id] = add(id, id + nx + 1, L0 * SQRT2, k * C.SHEAR);
          s2[id] = add(id + 1, id + nx, L0 * SQRT2, k * C.SHEAR);
        }
      }
    }
    var ns = si.length;
    var adj = [];
    for (i = 0; i < N; i++) adj.push([]);
    for (i = 0; i < ns; i++) {
      adj[si[i]].push([sj[i], i]);
      adj[sj[i]].push([si[i], i]);
    }
    return {
      params: { nx: nx, ny: ny, restLen: L0, stiffness: k, ballRadius: R, tearStrain: tear },
      nx: nx, ny: ny, N: N, L0: L0, k: k, R: R, tear: tear, mode: mode, y0: y0, w: w, d: d,
      pos: pos, vel: vel, acc: acc, pstart: pstart,
      fixed: fixed, contact: contact, attached: attached, gone: gone,
      si: Int32Array.from(si), sj: Int32Array.from(sj),
      sl: Float64Array.from(sl), sk: Float64Array.from(sk),
      sh: sh, sv: sv, s1: s1, s2: s2, ns: ns, adj: adj,
      alive: new Uint8Array(ns).fill(1),
      breakStrain: new Float64Array(ns), breakStep: new Int32Array(ns),
      broken: [], torn: false, peak: 0, strainNow: 0,
      stepNo: 0, dampingOn: mode === 'clamp', firstContactStep: null, fallTime: null,
      restCounter: 0, contactCount: 0,
      status: mode === 'ball' ? 'falling' : 'settling',
      center: (ny >> 1) * nx + (nx >> 1),
      proj: new Float64Array(3 * N)
    };
  };

  /* ---------- 单步推进：位置 Verlet（半步漂移—算力—半步漂移） ---------- */

  function attachedSet(c) {
    var N = c.N, att = new Uint8Array(N), stack = [], i, q, list;
    if (c.mode === 'ball') {
      for (i = 0; i < N; i++) if (c.contact[i]) { att[i] = 1; stack.push(i); }
    } else {
      for (i = 0; i < N; i++) if (c.fixed[i]) { att[i] = 1; stack.push(i); }
    }
    var adj = c.adj, alive = c.alive;
    while (stack.length) {
      i = stack.pop();
      list = adj[i];
      for (q = 0; q < list.length; q++) {
        if (alive[list[q][1]] && !att[list[q][0]]) { att[list[q][0]] = 1; stack.push(list[q][0]); }
      }
    }
    return att;
  }

  function bookkeeping(c) {
    if (!c.dampingOn) return;
    var att;
    if (c.broken.length) {
      att = attachedSet(c);
      c.attached = att;
    } else if (c.mode === 'ball' && c.contactCount === 0) {
      att = new Uint8Array(c.N);
      c.attached = att;
    } else {
      att = c.attached;
    }
    var pos = c.pos, vel = c.vel, N = c.N;
    var vmax = 0, pending = false, i, o, sp, q, list;
    for (i = 0; i < N; i++) {
      if (c.fixed[i]) continue;
      if (att[i]) {
        o = 3 * i;
        sp = Math.sqrt(vel[o] * vel[o] + vel[o + 1] * vel[o + 1] + vel[o + 2] * vel[o + 2]);
        if (sp > vmax) vmax = sp;
      } else if (pos[3 * i + 1] < C.Y_OUT) {
        c.gone[i] = 1;
        list = c.adj[i];
        for (q = 0; q < list.length; q++) c.alive[list[q][1]] = 0;
      } else {
        pending = true;
      }
    }
    if (vmax < C.REST_SPEED && !pending) c.restCounter++;
    else c.restCounter = 0;
    if (c.restCounter >= C.REST_STEPS) c.status = 'rest';
  }

  CLOTH.step = function (c) {
    var pos = c.pos, vel = c.vel, acc = c.acc, pstart = c.pstart;
    var fixed = c.fixed, gone = c.gone, N = c.N, i, o, m, s;
    for (i = 0; i < N; i++) {
      o = 3 * i;
      pstart[o] = pos[o];
      pstart[o + 1] = pos[o + 1];
      pstart[o + 2] = pos[o + 2];
      if (fixed[i] || gone[i]) continue;
      pos[o] += vel[o] * HDT;
      pos[o + 1] += vel[o + 1] * HDT;
      pos[o + 2] += vel[o + 2] * HDT;
    }
    for (i = 0; i < N; i++) {
      o = 3 * i;
      acc[o] = 0;
      acc[o + 1] = -C.G;
      acc[o + 2] = 0;
    }
    var peak = 0, ns = c.ns, si = c.si, sj = c.sj, sl = c.sl, sk = c.sk, alive = c.alive;
    for (s = 0; s < ns; s++) {
      if (!alive[s]) continue;
      var a3 = 3 * si[s], b3 = 3 * sj[s];
      var dx = pos[b3] - pos[a3], dy = pos[b3 + 1] - pos[a3 + 1], dz = pos[b3 + 2] - pos[a3 + 2];
      var ln = Math.sqrt(dx * dx + dy * dy + dz * dz);
      if (ln < 1e-12) continue;
      var ext = ln - sl[s];
      var strain = ext / sl[s];
      if (strain > c.tear && c.broken.length < C.TEAR_LIMIT) {
        alive[s] = 0;
        c.broken.push(s);
        c.breakStrain[s] = strain;
        c.breakStep[s] = c.stepNo + 1;
        c.torn = true;
        if (strain > peak) peak = strain;
        continue;
      }
      if (strain > peak) peak = strain;
      var f = sk[s] * ext / ln;
      var fx = f * dx, fy = f * dy, fz = f * dz;
      acc[a3] += fx;
      acc[a3 + 1] += fy;
      acc[a3 + 2] += fz;
      acc[b3] -= fx;
      acc[b3 + 1] -= fy;
      acc[b3 + 2] -= fz;
    }
    if (peak > c.peak) c.peak = peak;
    c.strainNow = peak;
    var damp = c.dampingOn ? (1 - C.DRAG * DT) : 1;
    for (i = 0; i < N; i++) {
      if (fixed[i] || gone[i]) continue;
      o = 3 * i;
      for (m = 0; m < 3; m++) {
        var vm = (vel[o + m] + acc[o + m] * DT) * damp;
        vel[o + m] = vm;
        pos[o + m] += vm * HDT;
      }
    }
    c.stepNo++;
    if (c.fallTime === null && c.mode === 'ball') {
      var fall = c.y0 - pos[3 * c.center + 1];
      if (fall >= C.DROP) {
        var tp = (c.stepNo - 1) * DT;
        var prev = 0.5 * C.G * tp * tp;
        var frac = fall > prev ? (C.DROP - prev) / (fall - prev) : 1;
        c.fallTime = (c.stepNo - 1 + frac) * DT;
      }
    }
    CLOTH.applyContact(c);
    bookkeeping(c);
  };

  CLOTH.runToRest = function (c) {
    while (c.status !== 'rest' && c.stepNo < C.MAX_STEPS) CLOTH.step(c);
    return c;
  };

  /* ---------- 读数 ---------- */

  CLOTH.stats = function (c) {
    var top = c.mode === 'ball' ? c.R : c.y0;
    var pos = c.pos, vel = c.vel;
    var ymin = null, yminIndex = -1, mind = Infinity, vmax = 0;
    var att = 0, det = 0, gone = 0, i, o, y, d;
    for (i = 0; i < c.N; i++) {
      if (c.gone[i]) gone++;
      if (!c.attached[i]) { det++; continue; }
      att++;
      o = 3 * i;
      y = pos[o + 1];
      if (ymin === null || y < ymin) { ymin = y; yminIndex = i; }
      d = Math.sqrt(pos[o] * pos[o] + y * y + pos[o + 2] * pos[o + 2]);
      if (d < mind) mind = d;
      if (!c.fixed[i]) {
        d = Math.sqrt(vel[o] * vel[o] + vel[o + 1] * vel[o + 1] + vel[o + 2] * vel[o + 2]);
        if (d > vmax) vmax = d;
      }
    }
    /* 垂度只在布料碰到支撑之后才有意义：首次接触之前不读数（显示「—」，不画尺寸线）。 */
    var measured = !(c.mode === 'ball' && c.firstContactStep === null);
    return {
      supportTop: top, yMin: measured ? ymin : null, yMinIndex: measured ? yminIndex : -1,
      sag: (!measured || ymin === null) ? null : top - ymin,
      minDist: mind, maxSpeed: vmax,
      attachedCount: att, detachedCount: det, goneCount: gone
    };
  };

  CLOTH.breakList = function (c) {
    return c.broken.map(function (s) {
      return {
        index: s, a: c.si[s], b: c.sj[s], restLen: c.sl[s], stiffness: c.sk[s],
        strain: c.breakStrain[s], step: c.breakStep[s], shear: c.sl[s] !== c.L0
      };
    });
  };

  CLOTH.sliderToStiffness = function (t) {
    return Math.round(C.K_MIN * Math.pow(C.K_MAX / C.K_MIN, t / 1000) / 100) * 100;
  };

  CLOTH.stiffnessToSlider = function (k) {
    return Math.round(1000 * Math.log(k / C.K_MIN) / Math.log(C.K_MAX / C.K_MIN));
  };

  /* ---------- 相机（针孔投影，画布中心为光轴） ---------- */

  var CAM_POS = [0.85, 1.36, 2.10], CAM_TGT = [0, 0.06, 0];
  var HALF_H = 0.50, HALF_W = 0.56;

  CLOTH.camera = function (W, H) {
    var fx = CAM_TGT[0] - CAM_POS[0], fy = CAM_TGT[1] - CAM_POS[1], fz = CAM_TGT[2] - CAM_POS[2];
    var fl = Math.sqrt(fx * fx + fy * fy + fz * fz);
    fx /= fl; fy /= fl; fz /= fl;
    var rx = -fz, rz = fx;
    var rl = Math.sqrt(rx * rx + rz * rz);
    rx /= rl; rz /= rl;
    var ux = -rz * fy, uy = rz * fx - rx * fz, uz = rx * fy;
    /* scale 是单位深度处的像素数；乘以目标点深度后，目标点处画面半高为 HALF_H、半宽为 HALF_W */
    var scale = Math.min(H / (2 * HALF_H), W / (2 * HALF_W)) * fl;
    return { W: W, H: H, scale: scale, pos: CAM_POS, f: [fx, fy, fz], r: [rx, 0, rz], u: [ux, uy, uz] };
  };

  CLOTH.project = function (cam, x, y, z, out) {
    var dx = x - cam.pos[0], dy = y - cam.pos[1], dz = z - cam.pos[2];
    var xc = dx * cam.r[0] + dy * cam.r[1] + dz * cam.r[2];
    var yc = dx * cam.u[0] + dy * cam.u[1] + dz * cam.u[2];
    var zc = dx * cam.f[0] + dy * cam.f[1] + dz * cam.f[2];
    out[0] = cam.W / 2 + (xc / zc) * cam.scale;
    out[1] = cam.H / 2 - (yc / zc) * cam.scale;
    out[2] = zc;
    return out;
  };

  /* ---------- 绘制 ---------- */

  function hexToRgb(hex) {
    var h = hex.replace('#', '');
    if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
    return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
  }

  CLOTH.palette = function () {
    var cs = root.getComputedStyle(root.document.documentElement);
    function get(name) { return hexToRgb(cs.getPropertyValue(name).trim()); }
    function raw(name) { return cs.getPropertyValue(name).trim(); }
    return {
      cloth: get('--cloth'), clothLine: get('--cloth-line'),
      ball: get('--ball'), ballHi: get('--ball-hi'), ballLo: get('--ball-lo'),
      accent: get('--accent'), sub: get('--sub'), ink: get('--ink'),
      shadow: raw('--contact-shadow'), shadow0: raw('--contact-shadow-0')
    };
  };

  function rgb(base, s) { return CLOTH.rgb(base, s); }

  var LIGHT = (function () {
    var x = -0.35, y = 0.80, z = 0.49, l = Math.sqrt(x * x + y * y + z * z);
    return [x / l, y / l, z / l];
  })();

  function cellOpen(c, i, j) {
    var id = j * c.nx + i;
    return !(c.alive[c.sh[id]] && c.alive[c.sv[id]] && c.alive[c.sv[id + 1]] &&
      c.alive[c.sh[id + c.nx]] && c.alive[c.s1[id]] && c.alive[c.s2[id]]);
  }

  function facing(cam, x, y, z) {
    return x * (cam.pos[0] - x) + y * (cam.pos[1] - y) + z * (cam.pos[2] - z) > 0;
  }

  /* 一帧：远侧网格 → 球体与接触阴影 → 近侧网格 → 垂度标注。返回垂度标注的锚点。 */
  CLOTH.drawScene = function (ctx, cam, c, pal, opt) {
    var W = cam.W, H = cam.H, N = c.N, nx = c.nx, ny = c.ny, pos = c.pos, P = c.proj;
    var i, j, id, o, t = [0, 0, 0];
    ctx.clearRect(0, 0, W, H);
    for (i = 0; i < N; i++) {
      o = 3 * i;
      CLOTH.project(cam, pos[o], pos[o + 1], pos[o + 2], t);
      P[o] = t[0]; P[o + 1] = t[1]; P[o + 2] = t[2];
    }
    CLOTH.project(cam, 0, 0, 0, t);
    var zBall = t[2], ballMode = c.mode === 'ball';
    var items = [];
    var coarse = opt.tier === 2;

    function quad(a, b, cc, d, nContact, onSurface) {
      var ax = pos[3 * a], ay = pos[3 * a + 1], az = pos[3 * a + 2];
      var bx = pos[3 * b], by = pos[3 * b + 1], bz = pos[3 * b + 2];
      var dx = pos[3 * d], dy = pos[3 * d + 1], dz = pos[3 * d + 2];
      var e1x = bx - ax, e1y = by - ay, e1z = bz - az;
      var e2x = dx - ax, e2y = dy - ay, e2z = dz - az;
      var nxv = e1y * e2z - e1z * e2y, nyv = e1z * e2x - e1x * e2z, nzv = e1x * e2y - e1y * e2x;
      var nl = Math.sqrt(nxv * nxv + nyv * nyv + nzv * nzv) || 1;
      var lam = Math.abs((nxv * LIGHT[0] + nyv * LIGHT[1] + nzv * LIGHT[2]) / nl);
      var shade = 0.66 + 0.34 * lam;
      if (nContact === 4) shade *= 0.78;
      else if (nContact > 0) shade *= 0.88;
      var mx = (ax + bx + pos[3 * cc] + dx) / 4, my = (ay + by + pos[3 * cc + 1] + dy) / 4;
      var mz = (az + bz + pos[3 * cc + 2] + dz) / 4;
      var depth = (P[3 * a + 2] + P[3 * b + 2] + P[3 * cc + 2] + P[3 * d + 2]) / 4;
      var near = !ballMode || depth < zBall || (onSurface && facing(cam, mx, my, mz));
      items.push({
        kind: 0, depth: depth, near: near, color: rgb(pal.cloth, shade),
        x0: P[3 * a], y0: P[3 * a + 1], x1: P[3 * b], y1: P[3 * b + 1],
        x2: P[3 * cc], y2: P[3 * cc + 1], x3: P[3 * d], y3: P[3 * d + 1]
      });
    }

    function contactsOf(ids) {
      var n = 0;
      for (var q = 0; q < ids.length; q++) n += c.contact[ids[q]];
      return n;
    }

    for (j = 0; j < ny - 1; j++) {
      for (i = 0; i < nx - 1; i++) {
        id = j * nx + i;
        var a = id, b = id + 1, cc = id + nx + 1, d = id + nx;
        if (coarse && (i % 2 === 0) && (j % 2 === 0) && i + 2 < nx && j + 2 < ny &&
            !cellOpen(c, i, j) && !cellOpen(c, i + 1, j) && !cellOpen(c, i, j + 1) && !cellOpen(c, i + 1, j + 1)) {
          var a2 = id, b2 = id + 2, c2 = id + 2 * nx + 2, d2 = id + 2 * nx;
          quad(a2, b2, c2, d2, contactsOf([a2, b2, c2, d2]), contactsOf([a2, b2, c2, d2]) === 4);
          continue;
        }
        if (cellOpen(c, i, j)) continue;
        var nc = contactsOf([a, b, cc, d]);
        quad(a, b, cc, d, nc, nc === 4);
      }
    }

    function line(a, b) {
      var depth = (P[3 * a + 2] + P[3 * b + 2]) / 2;
      var onSurface = c.contact[a] && c.contact[b];
      var mx = (pos[3 * a] + pos[3 * b]) / 2, my = (pos[3 * a + 1] + pos[3 * b + 1]) / 2;
      var mz = (pos[3 * a + 2] + pos[3 * b + 2]) / 2;
      var near = !ballMode || depth < zBall || (onSurface && facing(cam, mx, my, mz));
      items.push({
        kind: 1, depth: depth, near: near,
        x0: P[3 * a], y0: P[3 * a + 1], x1: P[3 * b], y1: P[3 * b + 1]
      });
    }

    for (j = 0; j < ny; j++) {
      for (i = 0; i < nx; i++) {
        id = j * nx + i;
        if (coarse && (i % 2 || j % 2)) continue;
        if (i + 1 < nx && c.alive[c.sh[id]]) line(id, id + 1);
        if (j + 1 < ny && c.alive[c.sv[id]]) line(id, id + nx);
      }
    }

    items.sort(function (p, q) {
      if (p.near !== q.near) return p.near ? 1 : -1;
      if (p.depth !== q.depth) return q.depth - p.depth;
      return p.kind - q.kind;
    });

    CLOTH.drawClamps(ctx, cam, c, pal);
    var drawnBall = false, k;
    for (k = 0; k < items.length; k++) {
      var it = items[k];
      if (it.near && !drawnBall) {
        if (ballMode) {
          CLOTH.drawBall(ctx, cam, c, pal);
          CLOTH.drawContactShadow(ctx, cam, c, pal);
        }
        drawnBall = true;
      }
      if (it.kind === 0) {
        ctx.fillStyle = it.color;
        ctx.beginPath();
        ctx.moveTo(it.x0, it.y0);
        ctx.lineTo(it.x1, it.y1);
        ctx.lineTo(it.x2, it.y2);
        ctx.lineTo(it.x3, it.y3);
        ctx.closePath();
        ctx.fill();
        ctx.strokeStyle = it.color;
        ctx.lineWidth = 0.6;
        ctx.stroke();
      } else {
        ctx.strokeStyle = rgb(pal.clothLine, 1);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(it.x0, it.y0);
        ctx.lineTo(it.x1, it.y1);
        ctx.stroke();
      }
    }
    if (ballMode && !drawnBall) {
      CLOTH.drawBall(ctx, cam, c, pal);
      CLOTH.drawContactShadow(ctx, cam, c, pal);
    }
    return CLOTH.drawDimension(ctx, cam, c, pal);
  };

  /* 垂度标注：在画面上对齐两个被测点。
   *   下端 = 最低质点的投影（高度取最低的质点里投影最低的那个，也就是布面在画面上的最低点）；
   *   上端 = 支撑顶面参考点的投影（球顶；退化情形取与最低质点同一深度的右侧夹具点）。
   * 上下各一条水平虚线引线接到尺寸线；尺寸线是画面上的竖直线，画在布面最右端右侧 DIM.offset 像素处（不压布面）。
   * 返回标注锚点 [x, y]（尺寸线中点），无标注时返回 null。 */
  CLOTH.DIM = { offset: 24, tick: 5, tol: 1e-4 };

  CLOTH.drawDimension = function (ctx, cam, c, pal) {
    var st = CLOTH.stats(c);
    if (st.yMin === null) return null;
    var pos = c.pos, N = c.N, i, o, t = [0, 0, 0];
    var bot = null, bi = -1, xmax = -Infinity;
    for (i = 0; i < N; i++) {
      if (!c.attached[i]) continue;
      o = 3 * i;
      CLOTH.project(cam, pos[o], pos[o + 1], pos[o + 2], t);
      if (t[0] > xmax) xmax = t[0];
      if (pos[o + 1] > st.yMin + CLOTH.DIM.tol) continue;
      if (bot === null || t[1] > bot[1]) { bot = [t[0], t[1]]; bi = i; }
    }
    if (bot === null) return null;
    var top = [0, 0, 0];
    if (c.mode === 'ball') CLOTH.project(cam, 0, st.supportTop, 0, top);
    else CLOTH.project(cam, c.w / 2, st.supportTop, pos[3 * bi + 2], top);
    var xd = Math.min(Math.max(xmax, top[0]) + CLOTH.DIM.offset, cam.W - 140);
    /* 引线与尺寸线端点对齐到整数像素行（1px 的引线画在像素行中心 y + 0.5），线宽 1px / 2px 才能被准确量到 */
    var yt = Math.round(top[1]), yb = Math.round(bot[1]);
    ctx.strokeStyle = rgb(pal.sub, 1);
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(top[0], yt + 0.5);
    ctx.lineTo(xd, yt + 0.5);
    ctx.moveTo(bot[0], yb + 0.5);
    ctx.lineTo(xd, yb + 0.5);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.strokeStyle = rgb(pal.accent, 1);
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(xd, yt);
    ctx.lineTo(xd, yb);
    ctx.moveTo(xd - CLOTH.DIM.tick, yt);
    ctx.lineTo(xd + CLOTH.DIM.tick, yt);
    ctx.moveTo(xd - CLOTH.DIM.tick, yb);
    ctx.lineTo(xd + CLOTH.DIM.tick, yb);
    ctx.stroke();
    return [xd, (yt + yb) / 2];
  };
})(window);
