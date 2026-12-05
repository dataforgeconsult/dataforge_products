import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def test_signing_key():
    """A throwaway Ed25519 key that stands in for DataForge's licence key during tests."""
    import base64

    from cryptography.hazmat.primitives import serialization as S
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    k = Ed25519PrivateKey.generate()
    pem = k.private_bytes(S.Encoding.PEM, S.PrivateFormat.PKCS8, S.NoEncryption())
    pub = base64.b64encode(k.public_key().public_bytes(S.Encoding.Raw, S.PublicFormat.Raw)).decode()
    return pem, pub


@pytest.fixture(scope="session", autouse=True)
def enterprise_licence(test_signing_key):
    """Most tests exercise features, not tiers: run them under an Enterprise licence signed by the test key."""
    from datetime import date

    from reconix import licensing

    pem, pub = test_signing_key
    licensing.PUBLIC_KEY_B64 = pub
    os.environ["RECONIX_LICENSE"] = licensing.issue(pem, "Test suite", "enterprise", date(2099, 1, 1))
    from reconix.settings import reset_settings_cache

    reset_settings_cache()
    licensing.reset_cache()
    yield


@pytest.fixture(scope="session")
def workdir(tmp_path_factory):
    d = tmp_path_factory.mktemp("reconix")
    os.environ.update({
        "RECONIX_DATABASE_URL": f"sqlite:///{d}/test.db",
        "RECONIX_SPARK_MASTER_URL": "local[2]",
        "RECONIX_CHECKPOINT_DIR": str(d / "ckpt"),
        "RECONIX_HEARTBEAT_SECONDS": "2",
        "RECONIX_AI_GATEWAY_API_KEY": "test-key",
        "RECONIX_AI_AUTO_RUN_REPORT": "false",
        "RECONIX_KAFKA_ENABLED": "false",
        "RECONIX_SMTP_ENABLED": "false",
    })
    from reconix.settings import reset_settings_cache
    from reconix.store.db import init_db, reset_engine

    reset_settings_cache()
    reset_engine()
    init_db()
    data = d / "data"
    data.mkdir()
    subprocess.run([sys.executable, str(ROOT / "examples/data/generate.py"), "--out", str(data), "--date", "2026-11-05"],
                   check=True, capture_output=True)
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(scope="session")
def spark(workdir):
    pytest.importorskip("pyspark")
    from pyspark.sql import SparkSession

    s = (SparkSession.builder.master("local[2]").appName("reconix-tests")
         .config("spark.sql.shuffle.partitions", "4").config("spark.ui.enabled", "false").getOrCreate())
    s.sparkContext.setLogLevel("ERROR")
    yield s
    s.stop()


@pytest.fixture
def example_config(workdir):
    import yaml

    cfg = yaml.safe_load((ROOT / "examples/configs/card_settlement.yaml").read_text())
    cfg["parameters"].update({"data_dir": str(workdir / "data"), "out_dir": str(workdir / "out"), "run_date": "2026-11-05"})
    return cfg
