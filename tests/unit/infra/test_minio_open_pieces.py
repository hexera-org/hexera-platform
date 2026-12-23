# Responsibility: Verify MinioStore.open_pieces: a stored object read a piece at a time (22 Dec: a reply too long to be sent
#   whole is passed on as it is stored), known to be there before the first piece, its connection given back however
#   the reading ends.
# Boundaries: a stand-in client; the read over a real socket and what the reply does with it are
#   tests/unit/api/test_large_replies.py's.
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meshpipeline.adapters.object_storage.minio import MinioStore
from meshpipeline.contracts.object_storage import ObjectNotFound, OutsideObject, StorageError

pytest.importorskip("minio")
from minio.error import S3Error  # noqa: E402


class _Reply:
    def __init__(self, body: bytes, breaks_at: int | None = None):
        self.body, self.breaks_at, self.asked, self.ended = body, breaks_at, [], []

    def stream(self, amt):
        for at in range(0, len(self.body), amt):
            if self.breaks_at is not None and at >= self.breaks_at:
                raise ConnectionError("the store went away")
            self.asked.append(amt)
            yield self.body[at:at + amt]

    def close(self):
        self.ended.append("close")

    def release_conn(self):
        self.ended.append("release")


def _store(reply=None, error: str = "", asked=None):
    def get_object(_bucket, _key, **part):
        if asked is not None:
            asked.append(part)
        if error:
            raise S3Error(response=None, code=error, message="m", resource="r", request_id="q", host_id="h")
        return reply
    s = MinioStore.__new__(MinioStore)
    s._bucket, s._client = "b", lambda: SimpleNamespace(get_object=get_object)
    return s


def test_an_object_comes_in_pieces_and_its_connection_goes_back():
    size = 2 * MinioStore.READ_PIECE_BYTES + 5
    r = _Reply(bytes(size))
    got = _store(r).open_pieces(object_key="jobs/a/x.bin")
    assert r.asked == [], "nothing is read before it is asked for"
    assert [len(p) for p in got] == [MinioStore.READ_PIECE_BYTES] * 2 + [5]
    assert r.ended == ["close", "release"]


@pytest.mark.parametrize("code, says", [("NoSuchKey", ObjectNotFound), ("InternalError", StorageError)])
def test_what_cannot_be_read_is_known_before_the_first_piece(code, says):
    with pytest.raises(says):
        _store(error=code).open_pieces(object_key="jobs/a/x.bin")


def test_a_part_of_an_object_is_asked_for_alone_and_is_all_there_or_refused():
    r, asked = _Reply(b"12345"), []
    r.headers = {"Content-Length": "5"}
    assert b"".join(_store(r, asked=asked).open_pieces(object_key="jobs/a/x.bin", start=7, size=5)) == b"12345"
    assert asked == [{"offset": 7, "length": 5}] and r.ended == ["close", "release"]
    short = _Reply(b"123")                      # (a range that ends past the object: a store sends what there is)
    short.headers = {"Content-Length": "3"}
    with pytest.raises(OutsideObject):
        _store(short).open_pieces(object_key="jobs/a/x.bin", start=7, size=5)
    assert short.ended == ["close", "release"] and short.asked == []
    with pytest.raises(OutsideObject):
        _store(error="InvalidRange").open_pieces(object_key="jobs/a/x.bin", start=70, size=5)


def test_a_read_that_breaks_is_raised_and_one_given_up_is_let_go():
    broken = _Reply(bytes(3 * MinioStore.READ_PIECE_BYTES), breaks_at=MinioStore.READ_PIECE_BYTES)
    with pytest.raises(ConnectionError):
        list(_store(broken).open_pieces(object_key="jobs/a/x.bin"))
    left = _Reply(bytes(3 * MinioStore.READ_PIECE_BYTES))
    pieces = _store(left).open_pieces(object_key="jobs/a/x.bin")
    next(pieces)
    pieces.close()
    assert broken.ended == left.ended == ["close", "release"]
