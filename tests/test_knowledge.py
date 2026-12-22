import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
import json,io,zipfile
from phoneflow.assistant import knowledge as k
from phoneflow.adapters import wechat_inbox as wx

class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()))

    def add(self,scope="客服A",name="A款报价",value="100",**kw):
        return k.stage(self.work,scope,name,"销售确认原表",
                       facts=[{"key":"A款单价","value":value,"unit":"元","conditions":"20件起","locator":"表1!B4"}],**kw)

    def lookup(self,scope="客服A",when="2026-12-22"):
        return k.operation(self.work,"lookup",{"scope":scope,"question":"A款单价","at":when})

    def test_pending_separation_confirm_and_scope(self):
        doc=self.add()
        self.assertEqual(self.lookup()["status"],"unconfirmed")
        self.assertEqual(self.lookup("客服B")["status"],"missing")
        with self.assertRaises(LookupError):k.get_document(self.work,"客服B",doc["id"])
        k.change(self.work,"客服A",doc["id"],"confirm")
        result=self.lookup();self.assertEqual(result["status"],"confirmed")
        self.assertEqual(result["facts"][0]["value"],"100")
        self.assertEqual(result["facts"][0]["unit"],"元")
        self.assertEqual(result["facts"][0]["locator"],"表1!B4")

    def test_replace_explicit_restore_conflict_and_dates(self):
        a=self.add(); k.change(self.work,"客服A",a["id"],"confirm")
        b=self.add(value=120);self.assertEqual(self.lookup()["facts"][0]["value"],"100")
        with self.assertRaises(ValueError):k.change(self.work,"客服A",b["id"],"confirm")
        k.change(self.work,"客服A",b["id"],"confirm",replace=a["id"])
        self.assertEqual(self.lookup()["facts"][0]["value"],"120")
        k.change(self.work,"客服A",a["id"],"confirm",replace=b["id"])
        self.assertEqual(self.lookup()["facts"][0]["value"],"100")
        c=self.add(name="第二份报价",value=140,valid_until="2026-12-25")
        k.change(self.work,"客服A",c["id"],"confirm")
        self.assertEqual(self.lookup()["status"],"conflict")
        self.assertEqual(self.lookup(when="2026-12-26")["status"],"confirmed")
        k.change(self.work,"客服A",a["id"],"withdraw")
        self.assertEqual(self.lookup(when="2026-12-26")["status"],"expired")
        k.change(self.work,"客服A",c["id"],"withdraw")
        future=self.add(name="明年新报价",valid_from="2027-01-01")
        k.change(self.work,"客服A",future["id"],"confirm")
        self.assertEqual(self.lookup()["status"],"not_yet_effective")

    def test_file_inputs_and_excerpt(self):
        csv=k.read_blob("test.csv","key,value,unit,conditions\n数量,20,件,现货\n".encode())
        self.assertEqual(csv["facts"][0]["value"],"20")
        raw=io.BytesIO()
        with zipfile.ZipFile(raw,"w") as z:
            z.writestr("word/document.xml",'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>发货规则：确认后两个工作日</w:t></w:r></w:p></w:body></w:document>')
        doc=k.stage(self.work,"客服A","交付","测试文件",**k.read_blob("test.docx",raw.getvalue()))
        k.change(self.work,"客服A",doc["id"],"confirm")
        found=k.operation(self.work,"lookup",{"question":"发货规则","scope":"客服A","at":"2026-12-22"})
        self.assertTrue(found["facts"][0]["excerpt"])
        self.assertEqual(found["facts"][0]["locator"],"第1行")

    def test_citations_rechecked_on_old_wechat_draft(self):
        doc=self.add();k.change(self.work,"客服A",doc["id"],"confirm")
        refs=[self.lookup()["reference"]]
        self.assertTrue(k.references_valid(self.work,refs))
        wx.save_scope(self.work,"device","main",["甲"])
        rev=wx.store_context(self.work,"device","main","甲",{"messages":[{"text":"价格？"}],"unclassified_lines":[]})
        wx.save_draft(self.work,"device","main","甲",rev,"100元",refs)
        self.assertFalse(wx.get_context(self.work,"device","main","甲")["draft_stale"])
        new=self.add(value="110");k.change(self.work,"客服A",new["id"],"confirm",replace=doc["id"])
        self.assertFalse(k.references_valid(self.work,refs))
        old=wx.get_context(self.work,"device","main","甲")
        self.assertTrue(old["knowledge_stale"])
        self.assertTrue(old["draft_stale"])
        with self.assertRaises(LookupError):wx.save_draft(self.work,"device","main","甲",rev,"100元",refs)
        wx.save_draft(self.work,"device","main","甲",rev,"110元",[self.lookup()["reference"]])
        self.assertFalse(wx.get_context(self.work,"device","main","甲")["draft_stale"])

    def test_disconnected_not_guessed_and_precise_reference(self):
        self.assertEqual(k.Disconnected().lookup(k.Query("不存在","客服A","2026-12-22")).status,"unavailable")
        self.assertEqual(self.lookup()["status"],"missing")
        self.assertFalse(k.references_valid(self.work,[{"scope":"客服A","question":"A款单价","facts":[]}]))
        self.assertTrue(k.references_valid(self.work,[]))
