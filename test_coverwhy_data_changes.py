"""CSV producer, exact numeric/key accounting and portable CLI regressions."""
import csv
import errno
import io
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

from coverwhy_data_changes import (
    InputError,MAX_BYTES,MAX_CELL,MAX_COLUMNS,MAX_ROWS,MAX_SCHEMA_BYTES,
    compare,parse_csv,parse_schema,read_saved,summarize,
)


def schema(columns=None,keys=None):
    if columns is None:
        columns=[{"name":"id","type":"string","required":True},
                 {"name":"amount","type":"number","min":"0","max":"100","distribution":True,
                  "bins":["10","20"]},
                 {"name":"note","type":"string"},
                 {"name":"active","type":"boolean","required":True}]
    return parse_schema(json.dumps({"columns":columns,"primary_key":["id"] if keys is None else keys}).encode())


def table(header,*rows):
    text=io.StringIO(newline="")
    writer=csv.writer(text)
    writer.writerow(header)
    writer.writerows(rows)
    return parse_csv(text.getvalue().encode("utf-8"))


HEADER=("id","amount","note","active")


class InputTests(unittest.TestCase):
    def test_standard_writer_roundtrip_embedded_quotes_and_newlines(self):
        rows=[("α","10","quoted,\" value\r\nnext","true"),("β","11","=1+1","false"),("γ","12","","true")]
        t=table(HEADER,*rows)
        self.assertEqual(t.header,HEADER)
        self.assertEqual(t.rows,rows)
        self.assertEqual(parse_csv(b"\xef\xbb\xbfid,v\r\n1,x\r\n").rows,[("1","x")])
        self.assertEqual(parse_csv(b"id,v\r1,x").rows,[("1","x")])

    def test_random_standard_writer_roundtrips(self):
        rng=random.Random(812)
        alphabet='abc, "αβ\t\r\n'
        for _ in range(100):
            rows=[tuple("".join(rng.choice(alphabet) for _ in range(rng.randrange(25)))
                        for _ in range(3)) for _ in range(rng.randrange(15))]
            self.assertEqual(table(("a","b","c"),*rows).rows,rows)

    def test_malformed_or_duplicate_schema_rejected_without_values(self):
        candidates=(b"{}",b'{"columns":[]}',b'{"columns":[{"name":"x","type":"bad"}]}',
                    b'{"columns":[{"name":"x","name":"SECRET","type":"string"}]}',
                    b'{"columns":[{"name":"x","type":"number","min":1}]}',
                    b'{"columns":[{"name":"x","type":"number","min":"2","max":"1"}]}',
                    b'{"columns":[{"name":"x","type":"number","bins":["1"]}]}',
                    b'{"columns":[{"name":"x","type":"number","distribution":true,"bins":["2","1"]}]}',
                    b'{"columns":[{"name":"x","type":"boolean","min":"0"}]}',
                    b'{"columns":[{"name":"x","type":"string","required":"true"}]}',
                    b'{"columns":[{"name":"x","type":"string"}],"primary_key":["SECRET"]}',
                    b'{"columns":[{"name":"x","type":"string"}],"primary_key":["x","x"]}',
                    b'['*13+b']'*13,b"\xff",b" "*(MAX_SCHEMA_BYTES+1))
        for raw in candidates:
            with self.subTest(raw=raw[:80]),self.assertRaises(InputError) as cm:
                parse_schema(raw)
            self.assertNotIn("SECRET",str(cm.exception))

    def test_malformed_csv_aborts_not_partial(self):
        candidates=(b"",b"\n",b"id,id\n1,2",b"id, \n1,2",b"id,v\n1,2\n3,4,5",
                    b"id,v\n1\n",b"id,v\n1,2\n\n",b'id,v\n1,"SECRET',
                    b'id,v\n1,"SECRET"extra',b'id,v\n1,un"quoted',b"id,v\n1,\xff",
                    b"id,v\n1,\x00")
        for raw in candidates:
            with self.subTest(raw=raw),self.assertRaises(InputError) as cm:
                parse_csv(raw)
            self.assertNotIn("SECRET",str(cm.exception))

    def test_bounds_before_csv_reader(self):
        with self.assertRaises(InputError):
            parse_csv(b"x"*(MAX_BYTES+1))
        with patch("coverwhy_data_changes.csv.reader") as reader:
            for raw in (b"x\n"+b"y"*(MAX_CELL+1),b",".join([b"x"]*(MAX_COLUMNS+1)),
                        b"x\n"+b"v\n"*(MAX_ROWS+1)):
                with self.assertRaises(InputError):
                    parse_csv(raw)
            reader.assert_not_called()
        with patch("coverwhy_data_changes.MAX_CELLS",4):
            with self.assertRaises(InputError):
                parse_csv(b"a,b\n1,2\n3,4")
        with self.assertRaises(InputError):
            parse_csv(b'x\n"'+b'""'*(MAX_CELL+1)+b'"')

    def test_header_only_valid_and_blank_line_not_record(self):
        t=parse_csv(b"id,amount,note,active\n")
        r=summarize(t,schema())
        self.assertEqual(r["snapshot"]["rows"],0)
        self.assertEqual(r["snapshot"]["primary_key"]["unique_key_rows"],0)
        self.assertIsNone(r["column_quality"][1]["distribution"]["summary"])

    def test_regular_file_only(self):
        with tempfile.TemporaryDirectory() as temp:
            file=Path(temp)/"a.csv"
            file.write_bytes(b"id\n1\n")
            self.assertEqual(read_saved(str(file)),b"id\n1\n")
            for bad in ("https://example.test/private.csv",str(Path(temp)),str(Path(temp)/"missing")):
                with self.assertRaises(InputError):
                    read_saved(bad)
            link=Path(temp)/"link"
            try:
                link.symlink_to(file)
            except OSError:
                return
            with self.assertRaises(InputError):
                read_saved(str(link))


class ColumnTests(unittest.TestCase):
    def test_missing_invalid_range_are_distinct_and_absent_not_zero(self):
        rows=[("1","","", "true"),("2","NaN"," ","yes"),("3","-1","x","false"),
              ("4","150","text",""),("5","10","x","true")]
        r=summarize(table(HEADER,*rows),schema())
        amount=r["column_quality"][1]
        self.assertEqual((amount["missing"],amount["invalid_type"],amount["out_of_range"],amount["valid"]),(1,1,2,1))
        self.assertEqual(amount["distribution"]["parseable_count"],3)
        self.assertEqual(amount["distribution"]["excluded_missing_or_invalid"],2)
        self.assertEqual(amount["distribution"]["out_of_range_values_included"],2)
        self.assertEqual(amount["distribution"]["completeness"],"partial_parseable_values_only")
        self.assertEqual(amount["distribution"]["summary"],{"minimum":"-1","maximum":"150","median":"10","sum":"159"})
        self.assertEqual(amount["distribution"]["bins"]["counts"],[1,1,1])
        self.assertEqual(r["column_quality"][2]["missing"],1)
        self.assertEqual((r["column_quality"][3]["required_missing"],r["column_quality"][3]["invalid_type"]),(1,1))
        absent=summarize(table(("id","amount"),("1","1")),schema())
        self.assertEqual(absent["snapshot"]["absent_required_columns"],1)
        self.assertIsNone(absent["column_quality"][3]["missing"])
        self.assertFalse(absent["column_quality"][3]["present"])

    def test_exact_decimal_large_values_and_half_smallest_unit_median(self):
        s=schema([{"name":"n","type":"number","distribution":True}],[])
        r=summarize(table(("n",),("0",),("0",),("0.000000000001",),("1e-12",)),s)
        stats=r["column_quality"][0]["distribution"]["summary"]
        self.assertEqual(stats["median"],"0.0000000000005")
        self.assertEqual(stats["sum"],"0.000000000002")
        r=summarize(table(("n",),("1000000000000000000",),("1000000000000000000",),("999999999999999999.999999999999",)),s)
        self.assertEqual(r["column_quality"][0]["distribution"]["summary"]["sum"],
                         "2999999999999999999.999999999999")
        negative=summarize(table(("n",),("-1",),("-0.000000000001",),("0",),("1",)),s)
        self.assertEqual(negative["column_quality"][0]["distribution"]["summary"]["median"],"-0.0000000000005")

    def test_invalid_precision_nonfinite_unicode_and_integer_syntax(self):
        s=schema([{"name":"n","type":"number","distribution":True},{"name":"i","type":"integer"}],[])
        r=summarize(table(("n","i"),("1e99","1.0"),("0.0000000000001","1e0"),
                          ("Infinity","1"),("１２","-2"),(" 1","3"),("1000000000000000001","4"),
                          ("1.230000000000000","5")),s)
        self.assertEqual(r["column_quality"][0]["invalid_type"],6)
        self.assertEqual(r["column_quality"][1]["invalid_type"],2)
        self.assertEqual(r["column_quality"][0]["distribution"]["parseable_count"],1)
        self.assertIsNone(r["column_quality"][0]["distribution"]["summary"])

    def test_dates_booleans_and_undeclared_columns(self):
        s=schema([{"name":"date","type":"date"},{"name":"ok","type":"boolean"}],[])
        r=summarize(table(("date","ok","x"),("2024-02-29","true",""),("2025-02-29","True","a"),
                          ("20250101","1","b")),s)
        self.assertEqual(r["column_quality"][0]["invalid_type"],2)
        self.assertEqual(r["column_quality"][1]["invalid_type"],2)
        self.assertEqual(r["snapshot"]["undeclared_columns"],1)
        self.assertIsNone(r["column_quality"][2]["valid"])
        self.assertEqual(r["column_quality"][2]["missing"],1)

    def test_numeric_aggregates_are_opt_in_and_small_samples_suppressed(self):
        s=schema([{"name":"n","type":"number"}],[])
        r=summarize(table(("n",),("123456789",),("1",),("2",)),s)
        self.assertIsNone(r["column_quality"][0]["distribution"])
        self.assertNotIn("123456789",json.dumps(r))
        s=schema([{"name":"n","type":"number","distribution":True}],[])
        r=summarize(table(("n",),("123456789",),("2",)),s)
        self.assertIsNone(r["column_quality"][0]["distribution"]["summary"])
        self.assertNotIn("123456789",json.dumps(r))

    def test_missing_fraction_changes_when_equal_missing_counts_hide_rate_shift(self):
        a=table(HEADER,("1","","","true"),("2","1","","true"))
        b=table(HEADER,("1","","","true"),("2","1","","true"),
                ("3","2","","true"),("4","3","","true"))
        r=compare(a,b,schema())["column_quality"][1]
        self.assertEqual(r["observed_count_deltas"]["missing"],0)
        self.assertEqual(r["observed_missing_fraction_delta"],{"numerator":-1,"denominator":4})
        self.assertEqual(r["observed_numeric_count_delta"],2)
        self.assertIsNone(r["observed_numeric_deltas"])
        self.assertIsNone(r["observed_bin_count_deltas"])

    def test_schema_drift_header_order_missing_and_distribution(self):
        a=table(HEADER,("1","1","","true"),("2","2","x","true"),("3","3","y","false"))
        b=table(("active","amount","id","extra"),("true","3","1","new"),
                ("false","4","2","new"),("false","5","3",""))
        r=compare(a,b,schema())
        self.assertEqual(r["schema_changes"],{"added_columns":1,"removed_columns":1,"shared_columns":3,
                                             "relative_shared_header_order_changed":True,"same_header_set":False})
        money=r["column_quality"][1]
        self.assertEqual(money["observed_numeric_deltas"],{"minimum":"2","maximum":"2","median":"2","sum":"6"})
        self.assertEqual(money["numeric_scope_status"],"scope_unverified_descriptive_only")
        self.assertEqual(money["observed_bin_count_deltas"],[0,0,0])
        self.assertEqual(r["keyed_records"]["changed_on_shared_columns"],3)
        self.assertIsNone(r["column_quality"][2]["observed_count_deltas"]["missing"])
        self.assertEqual(compare(a,b,schema(),True)["column_quality"][1]["numeric_scope_status"],
                         "caller_attested_scope_not_verified")


class KeyTests(unittest.TestCase):
    def test_add_remove_update_reordering_not_false_updates(self):
        a=table(HEADER,("a","1","same","true"),("b","2","old","true"),("c","3","same","false"))
        b=table(("note","id","active","amount"),("same","c","false","3"),
                ("new","b","true","2"),("fresh","d","false","1"))
        r=compare(a,b,schema())
        k=r["keyed_records"]
        self.assertEqual((k["matched_unique_records"],k["added_unique_records"],k["removed_unique_records"],
                          k["changed_on_shared_columns"],k["equal_on_shared_columns"]),(2,1,1,1,1))
        self.assertEqual((k["before_accounted_rows"],k["after_accounted_rows"]),(3,3))
        self.assertEqual(r["column_quality"][2]["matched_records_with_changed_text"],1)
        self.assertEqual(r["column_quality"][0]["matched_records_with_changed_text"],0)

    def test_duplicate_either_side_excludes_all_rows_from_guessed_matches(self):
        a=table(HEADER,("a","1","","true"),("a","2","","true"),("b","1","","true"),
                ("gone","2","","true"),("gone","3","","true"),("","4","","true"))
        b=table(HEADER,("a","1","","true"),("b","2","","true"),("b","3","","true"),
                ("new","1","","true"),("new","2","","true"),("fresh","2","","true"))
        r=compare(a,b,schema()); k=r["keyed_records"]
        self.assertEqual(k["matched_unique_records"],0)
        self.assertEqual(k["added_unique_records"],1)
        self.assertEqual(k["removed_unique_records"],0)
        self.assertEqual(k["ambiguous_key_groups_either_snapshot"],4)
        self.assertEqual((k["before_rows_in_ambiguous_groups"],k["after_rows_in_ambiguous_groups"]),(5,5))
        self.assertEqual((k["before_unclassified_rows"],k["after_unclassified_rows"]),(6,5))
        self.assertEqual((k["before_accounted_rows"],k["after_accounted_rows"]),(6,6))
        self.assertEqual(r["before"]["primary_key"]["excess_duplicate_rows"],2)

    def test_composite_key_boundaries_exact_and_no_normalization(self):
        s=schema([{"name":"x","type":"string"},{"name":"y","type":"string"}],["x","y"])
        a=table(("x","y"),("ab","c"),("a","bc"),("01","A"),("01","a"),("a ","bc"),("","x"))
        b=table(("x","y"),("ab","c"),("a","bc"),("1","A"),("01","a"),("a","bc"),("","x"))
        r=compare(a,b,s)["keyed_records"]
        self.assertEqual(r["matched_unique_records"],2)
        self.assertEqual(r["ambiguous_key_groups_either_snapshot"],1)
        self.assertEqual(r["before_unclassified_rows"],2)
        self.assertEqual(r["after_unclassified_rows"],3)
        self.assertEqual((r["before_accounted_rows"],r["after_accounted_rows"]),(6,6))

    def test_declared_invalid_key_and_missing_key_field(self):
        s=schema([{"name":"id","type":"integer","min":"1"},{"name":"v","type":"string"}])
        a=table(("id","v"),("0","a"),("x","b"),("","c"),("1","d"))
        r=summarize(a,s)
        k=r["snapshot"]["primary_key"]
        self.assertEqual((k["invalid_key_rows"],k["missing_key_rows"],k["unique_key_rows"]),(2,1,1))
        b=table(("v",),("a",))
        self.assertFalse(compare(a,b,s)["keyed_records"]["available"])
        self.assertEqual(compare(a,b,s)["keyed_records"]["after_reason"],"declared_key_column_absent")

    def test_digest_collision_fails_without_false_match(self):
        a=table(HEADER,("a","1","","true"))
        b=table(HEADER,("b","1","","true"))
        with patch("coverwhy_data_changes._key_digest",return_value=b"collision"):
            with self.assertRaises(InputError):
                compare(a,b,schema())
            with self.assertRaises(InputError):
                summarize(table(HEADER,*a.rows,*b.rows),schema())

    def test_random_key_partition_accounting(self):
        rng=random.Random(319)
        for _ in range(100):
            aa=[(str(rng.randrange(20)) if rng.randrange(7) else "",str(rng.randrange(9)),"","true")
                for _ in range(rng.randrange(60))]
            bb=[(str(rng.randrange(20)) if rng.randrange(7) else "",str(rng.randrange(9)),"","true")
                for _ in range(rng.randrange(60))]
            r=compare(table(HEADER,*aa),table(HEADER,*bb),schema())["keyed_records"]
            self.assertEqual((r["before_accounted_rows"],r["after_accounted_rows"]),(len(aa),len(bb)))
            self.assertEqual(r["matched_unique_records"],r["changed_on_shared_columns"]+r["equal_on_shared_columns"])
            left={row[0] for row in aa if row[0] and sum(x[0]==row[0] for x in aa)==1}
            right={row[0] for row in bb if row[0] and sum(x[0]==row[0] for x in bb)==1}
            self.assertEqual(r["matched_unique_records"],len(left&right))

    def test_high_volume_standard_producer(self):
        n=20_000
        rows=[(str(i),str(i%50),"", "true") for i in range(n)]
        a=table(HEADER,*rows)
        b=table(HEADER,*rows[100:],*((str(i),"1","","true") for i in range(n,n+100)))
        r=compare(a,b,schema())
        self.assertEqual(r["before"]["rows"],n)
        self.assertEqual(r["keyed_records"]["matched_unique_records"],n-100)
        self.assertEqual(r["keyed_records"]["added_unique_records"],100)
        self.assertEqual(r["keyed_records"]["removed_unique_records"],100)
        self.assertEqual(r["keyed_records"]["changed_on_shared_columns"],0)


class CliTests(unittest.TestCase):
    def test_cli_privacy_and_read_only(self):
        script=Path(__file__).with_name("coverwhy_data_changes.py")
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            conf=folder/"PRIVATE_SCHEMA_PATH.json"; left=folder/"PRIVATE_LEFT_PATH.csv"; right=folder/"PRIVATE_RIGHT_PATH.csv"
            header="PRIVATE_HEADER,PRIVATE_NUM,PRIVATE_TEXT\n"
            left.write_text(header+'PRIVATE_KEY,1,"=EXEC(PRIVATE_FORMULA)"\nPRIVATE_KEY2,2,PRIVATE_EMAIL@example.test\nPRIVATE_KEY3,3,PRIVATE_NOTE\n',encoding="utf-8")
            right.write_text(header+'PRIVATE_KEY,2,"=EXEC(PRIVATE_FORMULA2)"\nPRIVATE_KEY2,4,PRIVATE_EMAIL@example.test\nPRIVATE_KEY4,5,PRIVATE_NOTE\n',encoding="utf-8")
            conf.write_text(json.dumps({"columns":[{"name":"PRIVATE_HEADER","type":"string"},
                {"name":"PRIVATE_NUM","type":"number","distribution":True},{"name":"PRIVATE_TEXT","type":"string"}],
                "primary_key":["PRIVATE_HEADER"]}),encoding="utf-8")
            before={p.name:p.read_bytes() for p in (conf,left,right)}
            command=[sys.executable,str(script),str(left),str(right),"--schema",str(conf)]
            for opt in ([],["--json"]):
                p=subprocess.run(command+opt,capture_output=True,text=True,check=True)
                self.assertNotIn("PRIVATE",p.stdout+p.stderr)
                self.assertNotIn("example.test",p.stdout+p.stderr)
                if opt:
                    self.assertEqual(json.loads(p.stdout)["keyed_records"]["matched_unique_records"],2)
                else:
                    self.assertIn("Unique keyed records: 2 matched",p.stdout)
            self.assertEqual({p.name:p.read_bytes() for p in (conf,left,right)},before)
            right.write_text(header+'PRIVATE_KEY,2,"PRIVATE_ERROR',encoding="utf-8")
            p=subprocess.run(command,capture_output=True,text=True)
            self.assertEqual(p.returncode,2)
            self.assertNotIn("PRIVATE",p.stdout+p.stderr)

    def test_stdin_and_invalid_cli_diagnostics(self):
        root=Path(__file__).parent
        script=root/"coverwhy_data_changes.py"
        with tempfile.TemporaryDirectory() as temp:
            conf=Path(temp)/"schema.json"
            conf.write_text('{"columns":[{"name":"id","type":"string"}]}',encoding="utf-8")
            cmd=[sys.executable,str(script),"-","--schema",str(conf),"--json"]
            p=subprocess.run(cmd,input="id\nsecret\n",text=True,capture_output=True,check=True)
            self.assertEqual(json.loads(p.stdout)["snapshot"]["rows"],1)
            p=subprocess.run(cmd+["--PRIVATE_OPTION"],text=True,capture_output=True)
            self.assertEqual(p.returncode,2)
            self.assertNotIn("PRIVATE_OPTION",p.stderr)

    def test_closed_pipe_no_shutdown_trace(self):
        script=Path(__file__).with_name("coverwhy_data_changes.py")
        with tempfile.TemporaryDirectory() as temp:
            conf=Path(temp)/"schema.json"; csv_file=Path(temp)/"input.csv"
            conf.write_text(json.dumps({"columns":[{"name":f"x{i}","type":"string"} for i in range(128)]}),encoding="utf-8")
            csv_file.write_text(",".join(f"x{i}" for i in range(128))+"\n",encoding="utf-8")
            proc=subprocess.Popen([sys.executable,str(script),str(csv_file),str(csv_file),"--schema",str(conf),"--json"],
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            assert proc.stdout is not None
            proc.stdout.close()
            proc.stdout=None
            _,stderr=proc.communicate(timeout=15)
            self.assertEqual(proc.returncode,0,stderr)
            self.assertNotIn(b"Traceback",stderr)

    def test_ordinary_output_failure_is_error(self):
        from coverwhy_data_changes import main
        with tempfile.TemporaryDirectory() as temp:
            conf=Path(temp)/"schema.json"; csv_file=Path(temp)/"input.csv"
            conf.write_text('{"columns":[{"name":"id","type":"string"}]}',encoding="utf-8")
            csv_file.write_text("id\n1\n",encoding="utf-8")
            fake=Mock(spec=io.TextIOBase)
            fake.fileno.return_value=1
            fake.isatty.return_value=False
            fake.encoding="utf-8"
            fake.write.side_effect=OSError(errno.ENOSPC,"private")
            stderr=io.StringIO()
            with patch("coverwhy_data_changes.sys.stdout",fake),patch("coverwhy_data_changes.sys.stderr",stderr),patch(
                "coverwhy_data_changes._discard_failed_stdout"
            ):
                self.assertEqual(main([str(csv_file),"--schema",str(conf)]),2)
            self.assertNotIn("private",stderr.getvalue())


if __name__=="__main__":
    unittest.main()
