"""One synchronous approval on a trusted local host. No UI or key storage here."""
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

from rts_foundation.skill_gate import digest
from . import runner
from .release import parse, require


_ACTIONS = {
    "demo": "デモを記録", "list": "保存名を一覧表示", "targets": "確認先を表示",
    "save": "条件を保存", "record": "確認結果を記録",
    "fit": "条件との一致を確認", "changes": "変更点を確認",
}
_JST = timezone(timedelta(hours=9))


def _view(ticket, token, payload):
    fields = runner.confirmation(ticket)
    require(digest(payload) == fields["input"])
    fields.update(
        sends=tuple(fields["sends"]), ticket_sha256=digest(ticket),
        commit=token["commit"], approval=token["approval"], issued=token["issued"],
        expires_jst=datetime.fromtimestamp(fields["expires"], _JST).isoformat(),
        action_label="次回の確認事項を表示" if fields["next_only"] else _ACTIONS[fields["action"]],
        database_label={"buyer": "購入者用", "demo": "デモ用"}[fields["database"]],
        payload=payload.decode("utf-8"),
    )
    return MappingProxyType(fields)


def perform(host, archive, request, *, confirm, sign, ttl=60):
    """Host-only callbacks. Never accept either callback from an agent or request.

    confirm(view) must present the full view to the authenticated owner as plain
    text, keep it private, and return view["ticket_sha256"] only for a fresh
    affirmative gesture on that exact view. Decline returns None. sign(ticket) must return the
    owner's detached signature over those exact bytes. Never retry on failure.
    """
    ticket = runner.prepare(host, archive, request, ttl=ttl)
    token = parse(ticket)
    with host.transaction() as db:
        runner._require_unspent(db, token["id"], request)
    view = _view(ticket, token, request.payload)
    confirmed = confirm(view)
    if type(confirmed) is not str or confirmed != view["ticket_sha256"]:
        return None

    # The owner can take time. Check again before asking for a signature.
    # Neither external callback runs under a ledger lock. execute independently
    # revalidates and consumes the permit under the existing transaction.
    with host.transaction() as db:
        current, _ = runner._envelope(host, db, archive, request, token["id"],
                                      token["issued"], token["expires"])
        require(current == ticket)
        runner._require_unspent(db, token["id"], request)
    return runner.execute(host, archive, request, ticket, sign(ticket))
