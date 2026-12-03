"""게임 에셋 추출 회귀 시험 (에셋 + Chrome 필요, I2L_ASSETS 가 없으면 이유를 남기고 건너뜀).

- Jill: 새 인스턴스에서 기본 자세 region 스프라이트(Reye2)가 mesh(Reye1)와 함께 보이던 버그 → wait0 이 원본 렌더와 정확히 같아야 함
- FNC: 원본 렌더러의 스프라이트 캐시 차이(mouth7) → 원본 순서로 다시 그린 것이 원본과 같아야 함
- 두 세트 모두 gfl_check.py 종료 코드 0
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools" / "rigdata"


@unittest.skipUnless(os.environ.get("I2L_ASSETS"), "I2L_ASSETS 가 없어 에셋 회귀 시험을 건너뜀")
class GflRegressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out = cls.tmp.name
        r = subprocess.run([sys.executable, str(TOOLS / "gfl_extract.py"), "--out", out, "--only", "Jill", "FNC",
                            "--frames", "4"], capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stdout + r.stderr
        cls.check = subprocess.run([sys.executable, str(TOOLS / "gfl_check.py"), "--out", out, "--no-images"],
                                   capture_output=True, text=True, encoding="utf-8")
        cls.report = json.loads((Path(out) / "gfl" / "_check" / "report.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_check_passes(self):
        self.assertEqual(self.check.returncode, 0, self.check.stdout[-2000:])

    def test_jill_wait0_matches_rendered_exactly(self):
        self.assertEqual(self.report["sets"]["Jill"]["wait0"]["render"]["max_diff"], 0)

    def test_fnc_difference_is_renderer_cache(self):
        r = self.report["sets"]["FNC"]["wait0"]["render"]
        self.assertGreater(r["max_diff"], 0)
        self.assertEqual(r["replay"]["max_diff"], 0)
        self.assertIn("mouth1:mouth7", r["aliased"])


if __name__ == "__main__":
    unittest.main()
