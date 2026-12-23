"""Douyin-specific read-only candidate, never registered for sending."""
from .social_private_view import DOUYIN, inbox_rows as _inbox, conversation as _conversation
PACKAGE=DOUYIN.package

def inbox_rows(tree,allowed):return _inbox(tree,allowed,DOUYIN)

def conversation(tree,recipient):return _conversation(tree,recipient,DOUYIN)
