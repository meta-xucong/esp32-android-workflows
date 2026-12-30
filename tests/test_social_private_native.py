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
 def test_douyin_new_inbox_and_duplicate_friend_card(self):
  from copy import deepcopy
  from phoneflow.adapters.social_private_native import douyin_unread_rows
  root,p,view,row=native_inbox(dy.PACKAGE)
  view.set('resource-id',dy.PACKAGE+':id/zbn')
  self.assertEqual(douyin_unread_rows(root),[])
  counter=n(row,dy.PACKAGE,'android.widget.TextView','[1110,1020][1140,1078]',desc='2')
  suggestion=deepcopy(row)
  suggestion.remove(suggestion[-1])
  suggestion.set('content-desc',TARGET+',朋友')
  n(suggestion,dy.PACKAGE,'android.widget.Button','[1020,1010][1180,1090]',desc='打招呼')
  view.append(suggestion)
  self.assertEqual([x.unread for x in douyin_unread_rows(root)],[2])
  counter.set('package','other.package')
  self.assertEqual(douyin_unread_rows(root),[])
  counter.set('package',dy.PACKAGE)
  counter.set('bounds','[1110,2050][1140,2108]')
  self.assertEqual(douyin_unread_rows(root),[])
  counter.set('bounds','[1110,1020][1140,1078]')
  counter.set('content-desc','3')
  self.assertEqual(douyin_unread_rows(root),[])
  counter.set('content-desc','2')
  view.append(deepcopy(row))
  self.assertEqual(douyin_unread_rows(root),[])
  self.assertEqual([item.unread for item in douyin_unread_rows(root,already_seen=lambda r,t:r is row)],[2])
  view.remove(view[-1])
  row.set('content-desc','其他人,未读2条消息,测试')
  self.assertEqual(douyin_unread_rows(root),[])
  n(p,dy.PACKAGE,'android.widget.EditText','[155,2527][799,2658]','msg_et')
  with self.assertRaises(TargetUnavailable):douyin_unread_rows(root)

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
  row.set('content-desc',TARGET+'，在线，2条未读,新消息,刚刚')
  self.assertEqual(xhs.inbox_rows(root,[TARGET])[0].unread,2)
  row.set('content-desc',TARGET+'，在线，3条未读,新消息,刚刚')
  self.assertIsNone(xhs.inbox_rows(root,[TARGET])[0].unread)
  row.set('content-desc',TARGET+'，在线，普通预览,2条未读,刚刚')
  self.assertIsNone(xhs.inbox_rows(root,[TARGET])[0].unread)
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
 def test_flat_douyin_chat_anchors_and_status(self):
  from phoneflow.adapters.social_private_native import DOUYIN,observed_rows,focused_placeholder,editor_busy
  pkg=dy.PACKAGE;root,p,_,_=native_inbox(pkg)
  header=n(p,pkg,'android.widget.TextView','[300,115][490,170]','vvx',TARGET)
  v=n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[0,239][1216,2360]','v5d')
  ed=n(p,pkg,'android.widget.EditText','[155,2527][799,2658]','msg_et','\u2006发消息或按住说话...',focused=True)
  ed.set('showing-hint-text','true');self.assertTrue(focused_placeholder(ed,DOUYIN))
  ed.set('showing-hint-text','false');self.assertFalse(focused_placeholder(ed,DOUYIN))
  ed.set('focused','false');self.assertTrue(editor_busy(ed,DOUYIN))
  for y,who,x,l,r in ((500,TARGET,41,173,566),(900,ME,1069,330,1043)):
   row=n(v,pkg,'android.view.ViewGroup',f'[0,{y}][1216,{y+300}]')
   n(row,pkg,'android.widget.TextView',f'[484,{y}][602,{y+57}]',desc='刚刚')
   n(row,pkg,'android.widget.Button',f'[{x},{y+70}][{x+95},{y+180}]',desc=who+'的头像',click=True)
   n(row,pkg,'android.widget.ImageView',f'[{l},{y+70}][{r},{y+205}]',desc='图片')
   n(row,pkg,'android.widget.TextView',f'[{l+34},{y+90}][{r-36},{y+170}]',desc='消息')
  n(row,pkg,'android.widget.ImageView','[102,987][174,1078]',desc='图片')
  n(row,pkg,'android.view.View','[794,1110][921,1185]',desc='已读',click=True)
  n(row,pkg,'android.widget.TextView','[855,1120][921,1175]',desc='已读')
  notice=n(v,pkg,'android.view.ViewGroup','[0,1240][1216,1320]')
  n(notice,pkg,'android.view.View','[80,1240][1136,1320]')
  caption=n(notice,pkg,'android.widget.TextView','[180,1250][1036,1310]',desc='新的应用提示')
  self.assertEqual([(x['actor'],x['text']) for x in observed_rows(root,TARGET,DOUYIN)[0]],[('customer','消息'),('operator','消息')])
  caption.set('clickable','true')
  self.assertEqual(observed_rows(root,TARGET,DOUYIN)[0][-1]['actor'],'unknown')
  caption.set('clickable','false')
  v[0][1].set('content-desc','同名者的头像')
  self.assertEqual(observed_rows(root,TARGET,DOUYIN)[0][0]['actor'],'unknown')
  n(row,pkg,'android.widget.TextView','[500,990][900,1040]',desc='分享标题')
  self.assertEqual(observed_rows(root,TARGET,DOUYIN)[0][-1]['actor'],'unknown')
  header.set('resource-id',pkg+':id/vwp')
  with self.assertRaises(TargetUnavailable):observed_rows(root,TARGET,DOUYIN)

 def test_follow_notification_distinct_from_dm_and_same_text_not_enough(self):
  from phoneflow.adapters.social_private_native import inbox,DOUYIN
  pkg=dy.PACKAGE;root,p,box,row=native_inbox(pkg)
  alert=n(box,pkg,'android.widget.Button','[0,1140][1216,1370]',desc=TARGET+',未读1条消息,关注了你',click=True)
  n(alert,pkg,'android.widget.ImageView','[49,1160][216,1327]',desc=TARGET)
  n(alert,pkg,'android.widget.TextView','[250,1180][437,1235]',desc=TARGET)
  n(alert,pkg,'android.widget.TextView','[250,1240][437,1280]',desc='关注了你')
  self.assertEqual(inbox(root,[TARGET],DOUYIN),[])
  n(alert,pkg,'android.widget.ImageView','[150,1280][210,1340]',desc='图片')
  self.assertEqual(inbox(root,[TARGET],DOUYIN),[])
  n(alert,pkg,'android.widget.ImageView','[70,1345][168,1370]',desc='图片')
  self.assertEqual([r.unread for r in inbox(root,[TARGET],DOUYIN)],[2])

 def test_douyin_image_between_two_texts_only_crops_the_inbound_bubble(self):
  from phoneflow.adapters.social_private_native import DOUYIN,observed_rows
  from phoneflow.social_attachment_review import select_images
  from phoneflow.social_media_reply import signature
  pkg=dy.PACKAGE;root,p,_,_=native_inbox(pkg)
  n(p,pkg,'android.widget.TextView','[300,115][490,170]','vvx',TARGET)
  v=n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[0,239][1216,2360]','v5d')
  n(p,pkg,'android.widget.EditText','[155,2527][799,2658]','msg_et')
  for y,height,text in ((500,118,'第一条'),(710,496,None),(1320,118,'补充说明')):
   row=n(v,pkg,'android.view.ViewGroup',f'[0,{y}][1216,{y+height}]')
   n(row,pkg,'android.widget.Button',f'[36,{y}][135,{y+98}]',desc=TARGET+'的头像',click=True)
   rect=f'[159,{y}][531,{y+height}]'
   hit=n(row,pkg,'android.view.View',rect,click=text is None)
   n(row,pkg,'android.widget.ImageView',rect,desc='图片')
   if text:n(row,pkg,'android.widget.TextView',f'[185,{y+18}][510,{y+90}]',desc=text)
  rows,_=observed_rows(root,TARGET,DOUYIN)
  self.assertEqual([r['kind'] for r in rows],['text','image','text'])
  plan=select_images(root,'douyin',TARGET,signature(rows))
  self.assertEqual(plan.previews,((2,(159,710,531,1206)),))
  edge=E.Element('node',{'package':pkg,'class':'android.view.ViewGroup','bounds':'[0,239][1216,270]'})
  n(edge,pkg,'android.widget.ImageView','[160,239][620,270]',desc='图片')
  v.insert(0,edge)
  self.assertEqual(signature(observed_rows(root,TARGET,DOUYIN)[0]),signature(rows))
  v.remove(edge);v.append(edge)
  self.assertEqual(observed_rows(root,TARGET,DOUYIN)[0][-1]['actor'],'unknown')
  v.remove(edge)
  v[1][1].set('clickable','false')
  self.assertEqual(observed_rows(root,TARGET,DOUYIN)[0][1]['actor'],'unknown')
  with self.assertRaises(TargetUnavailable):select_images(root,'douyin',TARGET,signature(rows))

 def test_custom_sticker_crop_ignores_reply_icon_and_read_status(self):
  from phoneflow.adapters.social_private_native import dy_flat_row
  pkg=dy.PACKAGE;parent=E.Element('hierarchy')
  for who,x,left,actor in ((TARGET,36,159,'customer'),(ME,945,557,'operator')):
   row=n(parent,pkg,'android.view.ViewGroup','[0,209][1080,650]')
   n(row,pkg,'android.widget.Button',f'[{x},209][{x+99},301]',desc=who+'的头像',click=True)
   rect=f'[{left},209][{left+364},573]'
   hit=n(row,pkg,'android.widget.Button',rect,desc='自定义表情包',click=True)
   n(row,pkg,'android.widget.ImageView',rect,desc='图片')
   if actor=='customer':
    n(row,pkg,'android.widget.Button','[556,339][771,449]',click=True)
    n(row,pkg,'android.widget.ImageView','[584,360][650,426]',desc='图片')
    n(row,pkg,'android.widget.TextView','[661,372][739,421]',desc='回复')
   else:
    n(row,pkg,'android.widget.TextView','[855,594][921,636]',desc='已读')
   item=dy_flat_row(row,TARGET,1080)
   self.assertEqual((item['actor'],item['kind'],item['sticker']),(actor,'image',True))
   self.assertEqual(item['preview_rect'],(left,209,left+364,573))
   hit.set('content-desc','有名称的 表情包')
   self.assertTrue(dy_flat_row(row,TARGET,1080)['sticker'])
   hit.set('content-desc','只是提到了表情包')
   self.assertIsNone(dy_flat_row(row,TARGET,1080))
   hit.set('content-desc','有名称的 表情包')
   hit.set('bounds','[556,339][771,449]')
   self.assertIsNone(dy_flat_row(row,TARGET,1080))

 def test_douyin_shared_video_targets_card_not_reaction_buttons(self):
  from phoneflow.adapters.social_private_native import dy_flat_row
  pkg=dy.PACKAGE;parent=E.Element('hierarchy')
  row=n(parent,pkg,'android.view.ViewGroup','[0,1095][1080,1932]')
  n(row,pkg,'android.widget.Button','[36,1168][135,1267]',desc=TARGET+'的头像',click=True)
  n(row,pkg,'android.view.View','[159,1168][622,1785]',desc='视频',click=True)
  n(row,pkg,'android.widget.ImageView','[187,1708][242,1763]',desc='图片')
  n(row,pkg,'android.widget.TextView','[250,1712][431,1758]',desc='作者')
  reaction=n(row,pkg,'android.widget.Button','[159,1796][306,1932]',desc='表情',click=True)
  item=dy_flat_row(row,TARGET,1080)
  self.assertEqual((item['kind'],item['author'],item['point']),('video_attachment','作者',(390,1476)))
  self.assertNotIn('title',item)
  reaction.set('bounds','[159,1196][306,1332]')
  self.assertIsNone(dy_flat_row(row,TARGET,1080))

 def test_outgoing_video_card_with_late_title_is_not_an_inbound_request(self):
  from phoneflow.adapters.social_private_native import dy_flat_row
  pkg=dy.PACKAGE;parent=E.Element('hierarchy')
  row=n(parent,pkg,'android.view.ViewGroup','[0,1095][1080,1932]')
  n(row,pkg,'android.widget.Button','[945,1168][1044,1267]',desc='我方的头像',click=True)
  card=n(row,pkg,'android.view.View','[458,1168][921,1785]',desc='视频',click=True)
  author=n(row,pkg,'android.widget.TextView','[540,1712][729,1758]',desc='创作者')
  n(row,pkg,'android.widget.TextView','[299,1700][402,1760]',desc='已读')
  item=dy_flat_row(row,TARGET,1080)
  self.assertEqual((item['actor'],item['kind'],item['author']),('operator','video_attachment','创作者'))
  self.assertNotIn('title',item)
  card.set('content-desc','演示构图 视频')
  self.assertEqual(dy_flat_row(row,TARGET,1080)['title'],'演示构图')
  author.set('bounds','[295,1712][402,1758]')
  self.assertIsNone(dy_flat_row(row,TARGET,1080))

 def test_xhs_unfocused_verified_placeholder_and_unknown_share(self):
  pkg=xhs.PACKAGE;root=E.Element('hierarchy');p=n(root,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
  n(p,pkg,'android.widget.TextView','[270,133][530,192]','0_resource_name_obfuscated',TARGET)
  v=n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[0,465][1216,2362]','0_resource_name_obfuscated')
  n(v,pkg,'android.widget.LinearLayout','[0,465][1216,995]');n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[0,2362][1216,2466]','0_resource_name_obfuscated')
  ed=n(p,pkg,'android.widget.EditText','[195,2525][897,2655]','0_resource_name_obfuscated','\u53d1\u6d88\u606f\u2026')
  c=xhs.conversation(root,TARGET);self.assertFalse(c['editor_busy']);self.assertEqual(c['unclassified_rows'],1)
  ed.set('focused','true');self.assertTrue(xhs.conversation(root,TARGET)['editor_busy'])
