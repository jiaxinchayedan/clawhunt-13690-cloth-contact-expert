/* contact.js — 接触：球面位置约束（不穿透）、位置级库仑摩擦、退化情形的夹具，以及球体与接触阴影的绘制。
 * 零构建、零外链；通过全局命名空间 CLOTH 暴露。实现全部自写。 */
(function (root) {
  'use strict';
  var CLOTH = root.CLOTH = root.CLOTH || {};

  CLOTH.rgb = function (base, s) {
    return 'rgb(' + Math.round(base[0] * s) + ',' + Math.round(base[1] * s) + ',' + Math.round(base[2] * s) + ')';
  };

  /* 每个时间步的接触处理：
   *   球半径 > 0：质点落在球面内时沿径向投影回球面（位置约束），去掉指向球内的法向速度；
   *               切向位移在摩擦锥内整体抵消（静摩擦），超出部分按库仑上限削减（动摩擦）。
   *   球半径 = 0：没有球面，约束不生效，接触质点数恒为 0（布料由两条对边夹具夹持，见 create）。 */
  CLOTH.applyContact = function (c) {
    var pos = c.pos, vel = c.vel, pstart = c.pstart, N = c.N, R = c.R;
    var mu = CLOTH.CONST.MU, tol = CLOTH.CONST.CONTACT_TOL;
    var cnt = 0, i, o;
    if (c.mode === 'ball') {
      var hit = false;
      for (i = 0; i < N; i++) {
        o = 3 * i;
        var x = pos[o], y = pos[o + 1], z = pos[o + 2];
        var d = Math.sqrt(x * x + y * y + z * z);
        if (d < R) {
          hit = true;
          var nx, ny, nz;
          if (d > 1e-12) { nx = x / d; ny = y / d; nz = z / d; }
          else { nx = 0; ny = 1; nz = 0; }
          var depth = R - d;
          var px = nx * R, py = ny * R, pz = nz * R;
          var vn = vel[o] * nx + vel[o + 1] * ny + vel[o + 2] * nz;
          if (vn < 0) {
            var ddx = x - pstart[o], ddy = y - pstart[o + 1], ddz = z - pstart[o + 2];
            var dn = ddx * nx + ddy * ny + ddz * nz;
            var tx = ddx - dn * nx, ty = ddy - dn * ny, tz = ddz - dn * nz;
            var lt = Math.sqrt(tx * tx + ty * ty + tz * tz);
            if (lt > 1e-15) {
              var lim = mu * depth;
              var removed = lt <= lim ? lt : lim;
              var f = removed / lt;
              px -= tx * f;
              py -= ty * f;
              pz -= tz * f;
              var dd = Math.sqrt(px * px + py * py + pz * pz);
              if (dd > 1e-12) { var s = R / dd; px *= s; py *= s; pz *= s; }
              else { px = nx * R; py = ny * R; pz = nz * R; }
              vel[o] -= vn * nx;
              vel[o + 1] -= vn * ny;
              vel[o + 2] -= vn * nz;
              var sc = 1 - f;
              vel[o] *= sc;
              vel[o + 1] *= sc;
              vel[o + 2] *= sc;
            } else {
              vel[o] -= vn * nx;
              vel[o + 1] -= vn * ny;
              vel[o + 2] -= vn * nz;
            }
          }
          pos[o] = px;
          pos[o + 1] = py;
          pos[o + 2] = pz;
          c.contact[i] = 1;
        } else {
          c.contact[i] = d <= R + tol ? 1 : 0;
        }
        cnt += c.contact[i];
      }
      if (hit && !c.dampingOn) {
        c.dampingOn = true;
        c.firstContactStep = c.stepNo;
        c.status = 'settling';
      }
    }
    c.contactCount = cnt;
  };

  /* ---------- 绘制 ---------- */

  function facing(cam, x, y, z) {
    return x * (cam.pos[0] - x) + y * (cam.pos[1] - y) + z * (cam.pos[2] - z) > 0;
  }

  function ballDisc(cam, c) {
    if (c.mode !== 'ball' || !(c.R > 0)) return null;
    var t = [0, 0, 0];
    CLOTH.project(cam, 0, 0, 0, t);
    var d2 = cam.pos[0] * cam.pos[0] + cam.pos[1] * cam.pos[1] + cam.pos[2] * cam.pos[2];
    return { x: t[0], y: t[1], r: cam.scale * c.R / Math.sqrt(d2 - c.R * c.R) };
  }

  /* 哑光深色球体：只有明暗过渡，没有高光。 */
  CLOTH.drawBall = function (ctx, cam, c, pal) {
    var disc = ballDisc(cam, c);
    if (!disc) return;
    var g = ctx.createRadialGradient(disc.x - 0.35 * disc.r, disc.y - 0.42 * disc.r, 0.08 * disc.r, disc.x, disc.y, disc.r);
    g.addColorStop(0, CLOTH.rgb(pal.ballHi, 1));
    g.addColorStop(0.55, CLOTH.rgb(pal.ball, 1));
    g.addColorStop(1, CLOTH.rgb(pal.ballLo, 1));
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(disc.x, disc.y, disc.r, 0, 2 * Math.PI);
    ctx.fill();
  };

  /* 接触处阴影：贴住球面且朝向相机的质点各画一团软影，裁剪在球面内；
   * 布边之外的球面上露出的那一圈就是接触阴影。 */
  CLOTH.drawContactShadow = function (ctx, cam, c, pal) {
    var disc = ballDisc(cam, c);
    if (!disc) return;
    var pos = c.pos, P = c.proj, N = c.N, i, o;
    ctx.save();
    ctx.beginPath();
    ctx.arc(disc.x, disc.y, disc.r, 0, 2 * Math.PI);
    ctx.clip();
    for (i = 0; i < N; i++) {
      if (!c.contact[i]) continue;
      o = 3 * i;
      if (!facing(cam, pos[o], pos[o + 1], pos[o + 2])) continue;
      var r = 1.6 * c.L0 * cam.scale / P[o + 2];
      var g = ctx.createRadialGradient(P[o], P[o + 1], 0, P[o], P[o + 1], r);
      g.addColorStop(0, pal.shadow);
      g.addColorStop(1, pal.shadow0);
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(P[o], P[o + 1], r, 0, 2 * Math.PI);
      ctx.fill();
    }
    ctx.restore();
  };

  /* 退化情形（球半径为 0）的两条夹具：夹住布料 x 方向的两条对边。 */
  CLOTH.drawClamps = function (ctx, cam, c, pal) {
    if (c.mode !== 'clamp') return;
    var a = [0, 0, 0], b = [0, 0, 0], hw = c.w / 2, hd = c.d / 2, pad = 0.03;
    ctx.strokeStyle = CLOTH.rgb(pal.ink, 1);
    ctx.lineWidth = 4;
    ctx.lineCap = 'round';
    [-hw, hw].forEach(function (x) {
      CLOTH.project(cam, x, c.y0, -hd - pad, a);
      CLOTH.project(cam, x, c.y0, hd + pad, b);
      ctx.beginPath();
      ctx.moveTo(a[0], a[1]);
      ctx.lineTo(b[0], b[1]);
      ctx.stroke();
    });
    ctx.lineCap = 'butt';
  };
})(window);
