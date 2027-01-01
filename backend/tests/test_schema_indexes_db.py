"""After migration 0018, no foreign key lacks a leading index.

Needs ``DATABASE_URL``. Read-only: it inspects ``pg_index`` and ``pg_constraint``.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class ForeignKeyIndexTests(unittest.TestCase):
    def test_no_foreign_key_without_a_leading_index(self):
        from sqlalchemy import text
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            rows = db.execute(text("""
                SELECT conrelid::regclass::text AS child_table, a.attname AS column
                FROM pg_constraint c
                JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
                WHERE c.contype = 'f'
                  AND NOT EXISTS (
                      SELECT 1 FROM pg_index i
                      WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1])
                ORDER BY 1, 2
            """)).all()
        finally:
            db.close()
        self.assertEqual(rows, [], f"missing indexes: {rows}")


if __name__ == "__main__":
    unittest.main()
