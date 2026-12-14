"""Receipt tampering must not earn a passing outcome. Run on Xcode CPython 3.9.6."""
import contextlib
import csv
import io
from pathlib import Path
import unittest
from unittest.mock import patch

import report


class EvidenceTest(unittest.TestCase):
    def test_inconsistent_measurements_rejected(self):
        with Path(__file__).with_name("records.csv").open() as stream:
            records = list(csv.DictReader(stream))
        for update in (dict(cacheRead="-1339", totalTokens="122"),
                       dict(prompt_sha256="f"*64), dict(source_sha256="0"*64),
                       dict(model="other"), dict(run="00-read"), dict(stop="error")):
            altered = [dict(row) for row in records]
            altered[1].update(update)
            with self.subTest(update=update), patch.object(csv, "DictReader", return_value=altered), \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
                report.report()


if __name__ == "__main__":
    unittest.main()
