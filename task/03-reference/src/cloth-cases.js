/* 由 tools/make_cloth_cases.py 从 02-inputs/cloth_cases.csv 写出，请勿手改。 */
(function (root) {
  'use strict';
  var CLOTH = root.CLOTH = root.CLOTH || {};
  CLOTH.CASES = {
    source: '02-inputs/cloth_cases.csv',
    columns: ['case_id', 'nx', 'ny', 'rest_len', 'stiffness', 'ball_radius', 'tear_strain'],
    rows: [
      ['C1', 15, 15, 0.04, 32000, 0.18, 0.3],
      ['C2', 19, 19, 0.03, 40000, 0.18, 0.28],
      ['C3', 11, 11, 0.05, 48000, 0.15, 0.32],
      ['C4', 15, 15, 0.04, 32000, 0.2, 0.3],
      ['C5', 15, 15, 0.04, 32000, 0.1, 0.12],
      ['C6', 13, 13, 0.04, 40000, 0.0, 0.3],
    ]
  };
})(window);
