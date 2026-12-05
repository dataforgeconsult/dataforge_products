import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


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
