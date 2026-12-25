"""Anonymized structural fixtures based on the connected Android apps."""
import unittest
from xml.etree import ElementTree as E
from phoneflow.adapters import douyin_private as dy,xhs_private as xhs
from phoneflow.publishing import TargetUnavailable
TARGET='\u6d4b\u8bd5\u597d\u53cb';ME='\u6211\u7684\u8d26\u53f7';MSG='\u6d88\u606f'

def n(p,pkg,kind,b,id='',text='',desc='',click=False,focused=False):
 return E.SubElement(p,'node',{'package':pkg,'class':kind,'bounds':b,'resource-id':pkg+':id/'+id if id else '',
                              'text':text,'content-desc':desc,'clickable':str(click).lower(),'enabled':'true','focused':str(focused).lower()})

def native_inbox(pkg):
 root=E.Element('hierarchy');p=n(root,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
 n(p,pkg,'android.widget.TextView','[550,125][660,200]','tv_title' if pkg==dy.PACKAGE else '0_resource_name_obfuscated',MSG)
 if pkg==dy.PACKAGE:
  ribbon=n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[3,390][1216,680]','ti+')
  n(ribbon,pkg,'android.widget.TextView','[770,600][978,660]','efx',TARGET)
  view=n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[0,680][1216,2529]','ze-')
  row=n(view,pkg,'android.widget.Button','[0,896][1216,1111]',desc=TARGET+',\u672a\u8bfb2\u6761\u6d88\u606f,\u6d4b\u8bd5',click=True)
  n(row,pkg,'android.widget.ImageView','[49,921][216,1088]',desc=TARGET)
  n(row,pkg,'android.widget.ImageView','[165,1037][217,1089]',desc='\u5728\u7ebf')
  n(row,pkg,'android.widget.TextView','[258,935][558,1000]',text=TARGET,desc=TARGET)
 else:
  view=n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[0,250][1216,2542]','0_resource_name_obfuscated')
  row=n(view,pkg,'android.view.ViewGroup','[0,641][1216,875]','0_resource_name_obfuscated',desc=TARGET+',2\u6761\u672a\u8bfb\u6d88\u606f',click=True)
  r=n(row,pkg,'android.widget.RelativeLayout','[0,641][1216,875]','0_resource_name_obfuscated',click=True)
  n(r,pkg,'android.widget.ImageView','[52,680][208,836]','0_resource_name_obfuscated',click=True)
  g=n(r,pkg,'android.view.ViewGroup','[208,641][1073,749]','0_resource_name_obfuscated')
  n(g,pkg,'android.widget.TextView','[247,690][507,749]','0_resource_name_obfuscated',TARGET)
  n(view,pkg,'androidx.recyclerview.widget.RecyclerView','[0,2394][1216,2542]','0_resource_name_obfuscated')
 return root,p,view,row

class NativeSocialTests(unittest.TestCase):
 def test_douyin_ribbon_duplicate_and_bare_number(self):
  root,p,view,row=native_inbox(dy.PACKAGE)
  self.assertEqual([(r.name,r.unread) for r in dy.inbox_rows(root,[TARGET])],[(TARGET,2)])
  row.set('content-desc',TARGET+',42'); self.assertIsNone(dy.inbox_rows(root,[TARGET])[0].unread)
  n(p,dy.PACKAGE,'android.widget.EditText','[155,2527][799,2658]','msg_et')
  with self.assertRaises(TargetUnavailable):dy.inbox_rows(root,[TARGET])
 def test_xhs_obfuscated_title_group_and_nested_list(self):
  root,p,view,row=native_inbox(xhs.PACKAGE)
  self.assertEqual([(r.name,r.unread) for r in xhs.inbox_rows(root,[TARGET])],[(TARGET,2)])
  row.set('content-desc',TARGET+',19'); self.assertIsNone(xhs.inbox_rows(root,[TARGET])[0].unread)
  self.assertEqual(xhs.inbox_rows(root,['19']),[])
  # Observed XHS: name, empty metadata, unread count, note preview, time.
  row.set('content-desc',TARGET+'，，2条未读,[note],yesterday')
  self.assertIsNone(xhs.inbox_rows(root,[TARGET])[0].unread)
  n(row,xhs.PACKAGE,'android.widget.TextView','[1112,752][1164,804]',text='2')
  self.assertEqual(xhs.inbox_rows(root,[TARGET])[0].unread,2)
  row.set('content-desc',TARGET+'，，3条未读,[note],yesterday')
  self.assertIsNone(xhs.inbox_rows(root,[TARGET])[0].unread)
 def test_douyin_chat_overlay_named_avatars_and_media_gap(self):
  root,p,_,_=native_inbox(dy.PACKAGE);pkg=dy.PACKAGE
  n(p,pkg,'android.widget.TextView','[332,125][596,178]','vwp',TARGET)
  v=n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[0,239][1216,2360]','v6i')
  n(p,pkg,'android.widget.EditText','[155,2527][799,2658]','msg_et')
  for y,who,x in ((500,TARGET,39),(800,ME,1069)):
   row=n(v,pkg,'android.widget.FrameLayout',f'[0,{y}][1216,{y+210}]')
   n(row,pkg,'android.widget.Button',f'[{x},{y}][{x+108},{y+108}]','dt_',desc=who+'\u7684\u5934\u50cf')
   b=n(row,pkg,'android.widget.LinearLayout',f'[173,{y}][1043,{y+210}]','content_layout')
   n(b,pkg,'android.widget.TextView',f'[212,{y+20}][1004,{y+150}]',text='hello')
  row=n(v,pkg,'android.widget.FrameLayout','[0,1100][1216,1500]');n(row,pkg,'android.widget.Button','[497,1100][1043,1500]','s3j',desc='share')
  c=dy.conversation(root,TARGET);self.assertEqual([m['actor'] for m in c['messages']],['customer','operator']);self.assertEqual(c['unclassified_rows'],1)
  with self.assertRaises(TargetUnavailable):dy.conversation(root,ME)
 def test_xhs_unfocused_verified_placeholder_and_unknown_share(self):
  pkg=xhs.PACKAGE;root=E.Element('hierarchy');p=n(root,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
  n(p,pkg,'android.widget.TextView','[270,133][530,192]','0_resource_name_obfuscated',TARGET)
  v=n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[0,465][1216,2362]','0_resource_name_obfuscated')
  n(v,pkg,'android.widget.LinearLayout','[0,465][1216,995]');n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[0,2362][1216,2466]','0_resource_name_obfuscated')
  ed=n(p,pkg,'android.widget.EditText','[195,2525][897,2655]','0_resource_name_obfuscated','\u53d1\u6d88\u606f\u2026')
  c=xhs.conversation(root,TARGET);self.assertFalse(c['editor_busy']);self.assertEqual(c['unclassified_rows'],1)
  ed.set('focused','true');self.assertTrue(xhs.conversation(root,TARGET)['editor_busy'])
