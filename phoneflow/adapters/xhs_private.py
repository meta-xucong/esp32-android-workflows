"""XHS-specific read-only candidate. Live semantics require device validation."""
from .social_private_view import XHS, inbox_rows as _inbox, conversation as _conversation
PACKAGE=XHS.package

def inbox_rows(tree,allowed):return _inbox(tree,allowed,XHS)

def conversation(tree,recipient):return _conversation(tree,recipient,XHS)
