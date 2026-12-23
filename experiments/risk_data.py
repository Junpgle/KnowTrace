"""Pinned external benchmarks. Each learner yields batches with no within-batch feedback."""

import argparse
import hashlib
import struct
import zlib
from itertools import groupby
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile

import pandas as pd

from .data import CHECKSUM, public

# Only de-identified learning records are needed. Do not fetch auxiliary surveys.
SNAPSHOTS = {
    "challenge.csv": (
        "JonathanSilver/pyKT/2bef7e926177725e3ddd79226895a67fa9b13cba/data/benchmarks/assistment_challenge/csv/assistment_challenge_test.csv",
        "64180739cd9a55b41b51cd2b068f9b0094182f30148a3a1c06137db3c9621d4e",
    ),
    "assist15.csv": (
        "pykt-team/pykt-toolkit/ccbaf37b07e3e7ff7b2415475b2faacb967d54ea/data/assist2015/2015_100_skill_builders_main_problems.csv",
        "9ed167cc189518e2c55c6208a6832a6fad0f3f8f23dac66b01ccbfa3a675a647",
    ),
    "statics.csv": (
        "jennyzhang0215/DKVMN/96c2834ae6968fbfb761b5ba96be26b054c7c1c3/data/STATICS/STATICS_test.csv",
        "aceadaab0d1504010cfe1eec8493ba8f02773a801b7cb6da3c266ced444432dd",
    ),
    "forget.csv": (
        "alyssa-sha/FORGET-SE/012f4ca56155140f5e5017dd336e4f9a5c5f249c/forget_se.csv",
        "7aefdfeb3f68614b07b6953bd101d2252b675ba8bc19d159c6664174bf3ec9a3",
    ),
    "unit.zip": (
        "yangyangyang-ailab/SLP-dataset/d83c1a42802532cab00717bcc1ad209bb73da42e/dataset/unittestRecord.zip",
        "620540f631271d8ffd430603a6da0475a49218486afcd003df5a393eff4cdc52",
    ),
}
SUBJECTS = ("BIO", "CHEM", "CN", "ENG", "GEO", "HIST", "MATH", "PHY")
EXTERNAL = ("assist15", "statics", "forget", *("slp_" + s for s in SUBJECTS))


HOLDOUT = ("challenge", "eedi")
EDNET = {
    "ednet.parquet": (
        "kt1/train-00000-of-00011.parquet",
        "7908e8d37925de5321877a7a62bfe082aa7cda38b415923e2b28e350fe61fdd9",
    ),
    "edquestions.parquet": (
        "questions/train-00000-of-00001.parquet",
        "90a63786bac294e1e9e20b6f78ab2ee787934159d95c3669c79768c69645f84d",
    ),
}
EEDI_URL = "https://dqanonymousdata.blob.core.windows.net/neurips-public/data.zip"
# Member offset, length including local header and descriptor, SHA-256 of raw CSV.
# No student demographic or question image files are required.
EEDI = {
    "train_task_3_4.csv": (
        644139593,
        12485403,
        "8bdbe55a310641f9e59caffbff2eac85da0b2f6c6b2bb99fa69922296f52a4e1",
    ),
    "answer_metadata_task_3_4.csv": (
        363792226,
        18659055,
        "f985269919d20a9e13eb8656b8472e1ba5e866e5869353593895161767b4ea91",
    ),
    "question_metadata_task_3_4.csv": (
        382599430,
        3674,
        "44204e3450d0a2298fef0d940677fcd7c373b43f994cd5fec1d7381aff95001b",
    ),
}


def eedi_member(name):
    start, size, _ = EEDI[name]
    req = Request(EEDI_URL, headers={"Range": f"bytes={start}-{start + size - 1}"})
    with urlopen(req, timeout=180) as response:
        if response.status != 206:
            raise ValueError("Expected a byte range from the public archive")
        data = response.read(size + 1)
    if len(data) != size or data[:4] != b"PK\x03\x04" or struct.unpack_from("<H", data, 8)[0] != 8:
        raise ValueError("Unexpected Eedi ZIP member")
    n, extra = struct.unpack_from("<HH", data, 26)
    if data[30 : 30 + n].decode().split("/")[-1] != name:
        raise ValueError("Eedi archive version changed")
    return zlib.decompressobj(-15).decompress(data[30 + n + extra :], 80_000_000)


def checked(folder, name, download=False):
    path = Path(folder) / name
    source, digest = (
        ("", EEDI[name][2]) if name in EEDI else (EDNET[name] if name in EDNET else SNAPSHOTS[name])
    )
    if path.exists():
        binary = path.read_bytes()
    elif download and name in EEDI:
        binary = eedi_member(name)
    elif download:
        prefix = (
            "https://huggingface.co/datasets/mgor/EDNet/resolve/main/"
            if name in EDNET
            else "https://raw.githubusercontent.com/"
        )
        with urlopen(prefix + source, timeout=300) as response:
            binary = response.read(180_000_000 if name in EDNET else 30_000_000)
    else:
        raise FileNotFoundError(path)
    if hashlib.sha256(binary).hexdigest() != digest:
        raise ValueError(f"Unexpected snapshot: {path}")
    if not path.exists():
        with path.open("xb") as f:
            f.write(binary)
    return path


def stream_table(df):
    """Order does not depend on scores. Tied timestamps share one prediction state."""
    rows = df.sort_values(["user", "time", "item"], kind="stable")[
        ["user", "time", "skill", "outcome"]
    ].itertuples(index=False, name=None)
    for uid, records in groupby(rows, key=lambda r: r[0]):
        yield (
            uid,
            [
                [(k, int(y)) for _, _, k, y in batch]
                for _, batch in groupby(records, key=lambda r: r[1])
            ],
        )


def sequences(file):
    """One complete three-line sequence per test learner (no timestamps provided)."""
    with file.open(encoding="utf-8") as f:
        for uid, line in enumerate(f):
            n = int(line.strip().rstrip(","))
            codes, labels = [
                list(map(int, next(f).strip().rstrip(",").split(","))) for _ in range(2)
            ]
            if len(codes) != n or len(labels) != n or not set(labels) <= {0, 1}:
                raise ValueError("Invalid three-line sequence")
            yield uid, [[pair] for pair in zip(codes, labels, strict=True)]


def external_table(folder, name, old):
    if name in ("eedi", "eedi_day"):
        t, answers, questions = [checked(folder, f) for f in EEDI]
        df = pd.read_csv(t, usecols=["UserId", "QuestionId", "AnswerId", "IsCorrect"])
        raw = len(df)
        dates = pd.read_csv(answers, usecols=["AnswerId", "DateAnswered"])
        df = df.merge(dates, on="AnswerId", validate="one_to_one").merge(
            pd.read_csv(questions), on="QuestionId", validate="many_to_one"
        )
        if (
            len(df) != raw
            or df.isna().any().any()
            or not df.IsCorrect.isin([0, 1]).all()
            or df.duplicated(["UserId", "QuestionId"]).any()
        ):
            raise ValueError("Unexpected Eedi join or labels")
        # Treat the complete subject list as ONE skill. No label replication.
        # Even for daily feedback, keep the same within-day update order.
        date = pd.to_datetime(df.DateAnswered)
        df["time"] = date.dt.normalize() if name == "eedi_day" else date
        df["item"] = (date.dt.hour * 60 + date.dt.minute) * (
            df.QuestionId.max() + 1
        ) + df.QuestionId
        return raw, df.rename(
            columns={"UserId": "user", "SubjectId": "skill", "IsCorrect": "outcome"}
        )
    if name.startswith("slp_"):
        subject = name.removeprefix("slp_")
        if subject not in SUBJECTS:
            raise ValueError("Unknown subject")
        # These rows have a trailing empty field absent from the header.
        with (
            ZipFile(checked(folder, "unit.zip")) as z,
            z.open(f"unittestRecord/unittestRecord-{subject}.csv") as f,
        ):
            df = pd.read_csv(f, index_col=False, na_values=["n.a."], low_memory=False)
        raw = len(df)
        df = df[~df.duplicated(["student_id", "exam_id", "question_id"], keep=False)].copy()
        df["time"] = pd.to_datetime(df.time_access, format="%Y/%m/%d %H:%M", errors="coerce")
        for col in ("score", "full_score"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna(subset=["time", "student_id", "question_id", "exam_id", "concept"])
        df = df[(df.full_score > 0) & ((df.score == 0) | (df.score == df.full_score))].copy()
        if df.groupby(["student_id", "exam_id"]).time.nunique().max() > 1:
            raise ValueError("A single test should be treated as one feedback batch")
        df["outcome"] = (df.score == df.full_score).astype(int)
        return raw, df.rename(
            columns={"student_id": "user", "question_id": "item", "concept": "skill"}
        )
    if name not in ("assist15", "forget"):
        raise ValueError("Unknown external dataset")
    df = pd.read_csv(checked(folder, name + ".csv"))
    raw = len(df)
    if name == "assist15":
        # Matching codes need not identify the same individual. Exclude all matches
        # with the older AS file as a conservative precaution.
        base = Path(old) / "as.csv"
        if hashlib.sha256(base.read_bytes()).hexdigest() != CHECKSUM["as"]:
            raise ValueError("Unknown prior AS file")
        previous = pd.read_csv(base, usecols=["user_id"], encoding="latin1").user_id
        df = df[~df.user_id.isin(previous)].copy()
        df["item"] = df.log_id
    else:
        df["item"] = df.qid
    df = df[~df.duplicated(["user_id", "log_id", "item"], keep=False)].dropna(
        subset=["user_id", "log_id", "item", "sequence_id"]
    )
    df = df[df.correct.isin([0, 1])]
    return raw, df.rename(
        columns={"user_id": "user", "sequence_id": "skill", "log_id": "time", "correct": "outcome"}
    )


def ednet(folder, bucket=0):
    """One fixed learner-level tenth of the first public KT1 shard, originally 0."""
    if type(bucket) is not int or not 0 <= bucket <= 9:
        raise ValueError("Expected a single EdNet bucket between 0 and 9")
    answers, questions = [checked(folder, key) for key in EDNET]
    return ednet_streams(answers, questions, (bucket,))


def ednet_streams(answers, questions, buckets):
    """Use whole interior learner blocks from a verified KT1 shard."""
    import duckdb

    with duckdb.connect(config={"threads": 2, "memory_limit": "750MB"}) as db:
        db.read_parquet(str(answers), file_row_number=True).create_view("answers")
        db.read_parquet(str(questions)).create_view("questions")
        # The file is grouped by learner. Discard both boundary blocks. No
        # outcomes, duration or sequence lengths enter the hash selection.
        runs = db.execute("""SELECT count(DISTINCT subject_id),
            count(*) FILTER (WHERE prior IS NULL OR prior <> subject_id) FROM
            (SELECT subject_id,lag(subject_id) OVER (ORDER BY file_row_number) AS prior
             FROM answers)""").fetchone()
        if runs[0] != runs[1]:
            raise ValueError("Noncontiguous EdNet shard")
        ids = db.execute("""SELECT subject_id FROM answers GROUP BY subject_id
                            ORDER BY min(file_row_number)""").fetchall()
        selected = [
            u
            for (u,) in ids[1:-1]
            if int.from_bytes(
                hashlib.sha256(("knowtrace/ednet-2026/" + u).encode()).digest()[:8], "big"
            )
            % 10
            in buckets
        ]
        keep = pd.DataFrame({"subject_id": selected})
        db.register("selected", keep)
        df = db.execute("""SELECT subject_id AS "user", solving_id AS "time",
                  question_id AS item, tags AS skill, is_correct AS outcome,
                  a.timestamp AS stamp, a.user_answer=q.correct_answer AS check_label
            FROM answers a JOIN selected USING(subject_id)
            LEFT JOIN questions q USING(question_id)""").df()
    raw = len(df)
    times = df.groupby(["user", "time"], sort=True).stamp.agg(["min", "max"])
    if (times["min"] <= times.groupby(level=0)["max"].shift()).any():
        raise ValueError("Overlapping EdNet bundles")
    df = df[~df.duplicated(["user", "time", "item"], keep=False)]
    df = df[df.skill.notna() & (df.skill != "-1")]
    df = df.dropna(subset=["check_label", "outcome"])
    if not df.outcome.eq(df.check_label).all():
        raise ValueError("EdNet grading mismatch")
    return raw, stream_table(df)


def dataset(name, old, folder):
    if name == "ednet":
        return ednet(folder)
    if name in ("as", "ct"):
        users = public(old, name)["test"]
        return sum(map(len, users.values())), (
            (user, [[v] for v in stream]) for user, stream in users.items()
        )
    if name in ("statics", "challenge"):
        rows = list(sequences(checked(folder, name + ".csv")))
        return sum(len(items) for _, items in rows), iter(rows)
    raw, df = external_table(folder, name, old)
    return raw, stream_table(df)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    folder.mkdir(exist_ok=True, parents=True)
    for filename in (*SNAPSHOTS, *EEDI, *EDNET):
        print(checked(folder, filename, download=True), "verified")
