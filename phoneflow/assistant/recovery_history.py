"""Local advisory statistics. No images, text, coordinates or runnable macros."""
from contextlib import closing
from pathlib import Path
import sqlite3

from ..device.hid_progress import digest


ACTIONS=frozenset(("ui.wait","ui.leave","ui.close","ui.obstacle","ui.collapse","ui.up","ui.edge_back","ui.continue","review.panel",
                   "review.relocate","review.search_again","review.results","review.find_search","review.reset_query"))


class History:
    def __init__(self,work,link,platform):
        self.path=Path(work)/".local"/"hid-experience.sqlite3"
        self.scope=digest([link.get("phone_sha256"),link.get("board_sha256"),platform,link.get("pointer")])
        self.enabled=bool(link.get("phone_sha256") and link.get("board_sha256") and platform in ("xhs","douyin"))
        self.pending=None

    def record(self,stage,trigger,surface,tool):
        self.finish(False)
        if self.enabled and tool in ACTIONS:
            self.pending=(self.scope,digest([stage,trigger,surface]),tool)

    def finish(self,advanced):
        item,self.pending=self.pending,None
        if not item:return
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with closing(sqlite3.connect(self.path,timeout=.1)) as db,db:
                db.execute("""CREATE TABLE IF NOT EXISTS experience(
                    device TEXT,scene TEXT,tool TEXT,attempts INTEGER,progress INTEGER,
                    PRIMARY KEY(device,scene,tool))""")
                db.execute("""INSERT INTO experience VALUES(?,?,?,1,?)
                    ON CONFLICT(device,scene,tool) DO UPDATE SET
                    attempts=attempts+1,progress=progress+excluded.progress""",(*item,int(advanced)))
        except (OSError,sqlite3.Error):pass

    def hints(self,stage,trigger,surface,allowed):
        if not self.enabled:return []
        try:
            if not self.path.is_file():return []
            with closing(sqlite3.connect(self.path,timeout=.1)) as db:
                rows=db.execute("""SELECT tool,attempts,progress FROM experience WHERE device=? AND scene=?
                    ORDER BY (progress+1.0)/(attempts+2) DESC, attempts DESC""",
                    (self.scope,digest([stage,trigger,surface])))
                return [dict(tool=t,attempts=a,advanced=p) for t,a,p in rows
                        if t in ACTIONS and t in allowed and type(a) is type(p) is int and 0<=p<=a][:3]
        except (OSError,sqlite3.Error):return []
