"""Edge tests for src/sync.py — JSON <-> SQLite import/export.

test_v02 pins the sync happy paths (export/import round trip,
refusal of a task referencing a missing project, duplicate ids
skipped). This file pins the direct edges that suite does not
reach:

  * exporting an empty database still writes all seven files,
    each a strict empty JSON array;
  * a missing per-table file on import is treated as an empty
    array, not an error;
  * a file whose top level is not a JSON array raises TypeError
    naming the file;
  * ``//`` full-line comments are stripped before parsing, so the
    JSONC-style seed shape imports;
  * a record with a missing or non-string id is refused, naming
    the table;
  * a person record with a blank name or an unknown role is
    refused on import;
  * a project record referencing a missing owner is refused;
  * an imported person's ``active`` flag round-trips: an inactive
    person stays inactive after export -> import;
  * importing the same export twice into a fresh database still
    yields one copy of each record (skip is by id, across runs).

Local tree only; temp SQLite database and temp dirs; stdlib
unittest only; synthetic data only.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import db, people, projects, sync

TABLE_FILES = ("people.json", "projects.json", "intakes.json",
               "milestones.json", "tasks.json", "evidence.json",
               "reviews.json")


class SyncEdgesTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        db.init_db(self.db_path)
        self.data_dir = os.path.join(self.tmpdir, "data")
        os.makedirs(self.data_dir)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _write(self, filename, payload):
        with open(os.path.join(self.data_dir, filename), "w",
                  encoding="utf-8") as f:
            if isinstance(payload, str):
                f.write(payload)
            else:
                json.dump(payload, f)

    def _count(self, db_path, table):
        conn = db.connect(db_path)
        try:
            return conn.execute(
                f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
        finally:
            conn.close()

    def test_export_empty_database_writes_seven_empty_arrays(self):
        out_dir = os.path.join(self.tmpdir, "out")
        sync.export_to_json(self.db_path, out_dir)
        for filename in TABLE_FILES:
            path = os.path.join(out_dir, filename)
            self.assertTrue(os.path.exists(path), filename)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), [], filename)

    def test_import_with_no_files_is_an_empty_no_op(self):
        db2 = os.path.join(self.tmpdir, "test2.db")
        sync.import_from_json(db2, self.data_dir)  # no files at all
        for table in ("people", "projects", "tasks"):
            self.assertEqual(self._count(db2, table), 0, table)

    def test_import_non_array_file_raises_type_error_naming_file(self):
        self._write("people.json", {"id": "p1"})
        with self.assertRaises(TypeError) as cm:
            sync.import_from_json(
                os.path.join(self.tmpdir, "x.db"), self.data_dir)
        self.assertIn("people.json", str(cm.exception))

    def test_import_strips_full_line_comments(self):
        self._write("people.json",
                    "// seed comment\n"
                    '[{"id": "p1", "name": "Jane Doe", "role": "Manager",'
                    ' "email": null, "active": true}]\n')
        db2 = os.path.join(self.tmpdir, "test2.db")
        sync.import_from_json(db2, self.data_dir)
        self.assertEqual(self._count(db2, "people"), 1)

    def test_import_record_missing_id_refused_naming_table(self):
        self._write("people.json", [{"name": "Jane Doe", "role": "Manager"}])
        with self.assertRaises(ValueError) as cm:
            sync.import_from_json(
                os.path.join(self.tmpdir, "x.db"), self.data_dir)
        self.assertIn("people", str(cm.exception))

    def test_import_record_non_string_id_refused(self):
        self._write("people.json",
                    [{"id": 42, "name": "Jane Doe", "role": "Manager"}])
        with self.assertRaises(ValueError):
            sync.import_from_json(
                os.path.join(self.tmpdir, "x.db"), self.data_dir)

    def test_import_person_blank_name_refused(self):
        self._write("people.json",
                    [{"id": "p1", "name": "  ", "role": "Manager"}])
        with self.assertRaises(ValueError) as cm:
            sync.import_from_json(
                os.path.join(self.tmpdir, "x.db"), self.data_dir)
        self.assertIn("p1", str(cm.exception))

    def test_import_person_unknown_role_refused_naming_role(self):
        self._write("people.json",
                    [{"id": "p1", "name": "Jane Doe", "role": "Wizard"}])
        with self.assertRaises(ValueError) as cm:
            sync.import_from_json(
                os.path.join(self.tmpdir, "x.db"), self.data_dir)
        self.assertIn("Wizard", str(cm.exception))

    def test_import_project_missing_owner_refused(self):
        self._write("projects.json",
                    [{"id": "pr1", "name": "Site", "owner_id": "ghost"}])
        with self.assertRaises(ValueError) as cm:
            sync.import_from_json(
                os.path.join(self.tmpdir, "x.db"), self.data_dir)
        self.assertIn("ghost", str(cm.exception))

    def test_inactive_person_stays_inactive_across_round_trip(self):
        pid = people.add_person(
            self.db_path, "Sam Lee", "Employee", "sam@example.com")
        people.set_active(self.db_path, pid, False)
        out_dir = os.path.join(self.tmpdir, "out")
        sync.export_to_json(self.db_path, out_dir)
        db2 = os.path.join(self.tmpdir, "test2.db")
        sync.import_from_json(db2, out_dir)
        row = people.get_person(db2, pid)
        self.assertIsNotNone(row)
        self.assertFalse(row["active"])

    def test_double_import_into_fresh_database_still_single_copy(self):
        manager = people.add_person(
            self.db_path, "Jane Doe", "Manager", "jane@example.com")
        projects.add_project(self.db_path, "Website", owner_id=manager)
        out_dir = os.path.join(self.tmpdir, "out")
        sync.export_to_json(self.db_path, out_dir)
        db2 = os.path.join(self.tmpdir, "test2.db")
        sync.import_from_json(db2, out_dir)
        sync.import_from_json(db2, out_dir)
        self.assertEqual(self._count(db2, "people"), 1)
        self.assertEqual(self._count(db2, "projects"), 1)


if __name__ == "__main__":
    unittest.main()
