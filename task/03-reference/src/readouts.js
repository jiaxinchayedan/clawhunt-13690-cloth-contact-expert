/* readouts.js — 读数区、工况表与取数接口。零构建、零外链；通过全局命名空间 CLOTH 暴露。 */
(function (root) {
  'use strict';
  var CLOTH = root.CLOTH = root.CLOTH || {};
  var C = CLOTH.CONST;
  var doc = root.document;

  /* 页面上的每个读数都从求解器状态格式化而来，这里是唯一的格式化入口。 */
  CLOTH.fmt = {
    fall: function (t) { return t === null ? '—' : t.toFixed(4); },
    sag: function (v) { return v === null ? '—' : (v * 1000).toFixed(1); },
    contact: function (n) { return String(n); },
    strain: function (v) { return (v * 100).toFixed(1); },
    tear: function (c) { return c.torn ? '撕裂' : '未撕裂'; },
    stiffness: function (k) { return (k / 1000).toFixed(1); },
    radius: function (r) { return r.toFixed(3); }
  };

  function setText(el, text) {
    if (el.textContent !== text) el.textContent = text;
  }

  CLOTH.createReadouts = function () {
    var el = {
      fall: doc.getElementById('ro-fall'),
      sag: doc.getElementById('ro-sag'),
      contact: doc.getElementById('ro-contact'),
      strain: doc.getElementById('ro-strain'),
      strainCap: doc.getElementById('ro-strain-cap'),
      tear: doc.getElementById('ro-tear'),
      tearCap: doc.getElementById('ro-tear-cap'),
      status: doc.getElementById('status'),
      sagLabel: doc.getElementById('sag-label')
    };
    return {
      el: el,
      update: function (c, st, paused) {
        setText(el.fall, CLOTH.fmt.fall(c.fallTime));
        setText(el.sag, CLOTH.fmt.sag(st.sag));
        setText(el.contact, CLOTH.fmt.contact(c.contactCount));
        setText(el.strain, CLOTH.fmt.strain(c.peak));
        setText(el.strainCap, '阈值 ' + CLOTH.fmt.strain(c.tear) + ' %');
        setText(el.tear, CLOTH.fmt.tear(c));
        setText(el.tearCap, '断裂 ' + c.broken.length + ' 根');
        var s = paused ? '已暂停' : (c.status === 'falling' ? '下落中' : (c.status === 'settling' ? '悬垂中' : '静止'));
        if (c.torn) s += ' · 撕裂';
        if (st.detachedCount > 0) s += ' · 脱落 ' + st.detachedCount + ' 点';
        setText(el.status, s);
        el.status.setAttribute('data-state', paused ? 'paused' : c.status);
        setText(el.sagLabel, '垂度 ' + CLOTH.fmt.sag(st.sag) + ' mm');
      },
      placeLabel: function (anchor) {
        if (!anchor) {
          el.sagLabel.hidden = true;
          return;
        }
        el.sagLabel.hidden = false;
        el.sagLabel.style.left = Math.round(anchor[0] + 12) + 'px';
        el.sagLabel.style.top = Math.round(anchor[1] - 12) + 'px';
      }
    };
  };

  /* 工况表：每行的接触质点数、最大应变、垂度都由同一个求解器按该行参数算到静止后得到。 */
  CLOTH.renderTable = function (tbody, rows) {
    tbody.textContent = '';
    rows.forEach(function (r) {
      var tr = doc.createElement('tr');
      tr.setAttribute('data-case', r.id);
      tr.tabIndex = 0;
      var cells = [
        r.id, r.nx + '×' + r.ny, CLOTH.fmt.stiffness(r.stiffness), CLOTH.fmt.radius(r.ballRadius),
        String(r.contactCount), CLOTH.fmt.strain(r.peakStrain), CLOTH.fmt.sag(r.sag), r.torn ? '撕裂' : '否'
      ];
      cells.forEach(function (text, i) {
        var td = doc.createElement('td');
        td.textContent = text;
        if (i >= 2) td.className = 'num';
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
  };

  /* 取数接口：返回当前求解器状态、读数文本与工况表结果，供判定脚本与复核使用。 */
  CLOTH.makeSnapshot = function (view) {
    var c = view.sim, st = CLOTH.stats(c);
    return {
      version: '1.0',
      params: {
        nx: c.nx, ny: c.ny, restLen: c.L0, stiffness: c.k, ballRadius: c.R, tearStrain: c.tear,
        mode: c.mode, g: C.G, dt: C.DT, drop: C.DROP, shear: C.SHEAR, drag: C.DRAG, mu: C.MU,
        contactTol: C.CONTACT_TOL, yOut: C.Y_OUT, restSpeed: C.REST_SPEED, restSteps: C.REST_STEPS,
        tearLimit: C.TEAR_LIMIT, maxSteps: C.MAX_STEPS
      },
      step: c.stepNo,
      time: c.stepNo * C.DT,
      status: c.status,
      paused: view.paused,
      tier: view.tier,
      tierMode: view.tierMode,
      fallTime: c.fallTime,
      firstContactStep: c.firstContactStep,
      peakStrain: c.peak,
      strainNow: c.strainNow,
      torn: c.torn,
      brokenCount: c.broken.length,
      broken: CLOTH.breakList(c),
      contactCount: c.contactCount,
      sag: st.sag,
      supportTop: st.supportTop,
      yMin: st.yMin,
      minDist: st.minDist,
      maxSpeed: st.maxSpeed,
      attachedCount: st.attachedCount,
      detachedCount: st.detachedCount,
      goneCount: st.goneCount,
      positions: Array.prototype.slice.call(c.pos),
      contact: Array.prototype.slice.call(c.contact),
      fixed: Array.prototype.slice.call(c.fixed),
      attached: Array.prototype.slice.call(c.attached),
      gone: Array.prototype.slice.call(c.gone),
      alive: Array.prototype.slice.call(c.alive),
      springs: {
        count: c.ns,
        structural: c.sh.filter(function (s) { return s >= 0; }).length + c.sv.filter(function (s) { return s >= 0; }).length,
        shear: c.s1.filter(function (s) { return s >= 0; }).length + c.s2.filter(function (s) { return s >= 0; }).length
      },
      readouts: {
        fall: doc.getElementById('ro-fall').textContent,
        sag: doc.getElementById('ro-sag').textContent,
        contact: doc.getElementById('ro-contact').textContent,
        strain: doc.getElementById('ro-strain').textContent,
        tear: doc.getElementById('ro-tear').textContent,
        status: doc.getElementById('status').textContent
      },
      table: view.results.map(function (r) {
        return {
          id: r.id, nx: r.nx, ny: r.ny, restLen: r.restLen, stiffness: r.stiffness,
          ballRadius: r.ballRadius, tearStrain: r.tearStrain, contactCount: r.contactCount,
          peakStrain: r.peakStrain, sag: r.sag, torn: r.torn, brokenCount: r.brokenCount, steps: r.steps
        };
      })
    };
  };
})(window);
