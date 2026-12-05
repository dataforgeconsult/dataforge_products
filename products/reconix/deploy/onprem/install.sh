#!/usr/bin/env bash
# Reconix on-prem / VM installer (RHEL 8/9, Rocky, Ubuntu 22.04/24.04).
# Run on the "edge" node(s) that host the API and worker (Spark drivers). Spark workers are installed separately.
#   sudo SPARK_VERSION=3.5.3 ./install.sh /path/to/reconix-1.0.0.tar.gz
set -euo pipefail
PKG="${1:?usage: install.sh <reconix source tarball or directory>}"
SPARK_VERSION="${SPARK_VERSION:-3.5.3}"
PY="${PYTHON:-python3.11}"
PREFIX=/opt/reconix
JARS="$PREFIX/jars"

echo ">> OS packages"
if command -v dnf >/dev/null; then
  dnf install -y java-17-openjdk-headless python3.11 python3.11-pip python3.11-devel gcc curl tar nfs-utils
elif command -v apt-get >/dev/null; then
  apt-get update && apt-get install -y openjdk-17-jre-headless python3.11 python3.11-venv python3.11-dev gcc curl tar nfs-common
fi

echo ">> user + directories"
id reconix >/dev/null 2>&1 || useradd -r -m -d /var/lib/reconix -s /sbin/nologin reconix
mkdir -p $PREFIX $JARS /etc/reconix /var/log/reconix /data/reconix/checkpoints
if [ -d "$PKG" ]; then cp -r "$PKG"/. $PREFIX/src; else mkdir -p $PREFIX/src && tar -xzf "$PKG" -C $PREFIX/src --strip-components=1; fi

echo ">> python virtualenv"
$PY -m venv $PREFIX/venv
$PREFIX/venv/bin/pip install --upgrade pip wheel
$PREFIX/venv/bin/pip install "pyspark==${SPARK_VERSION}" "$PREFIX/src[postgres,connectors]"

echo ">> web console"
if [ ! -f $PREFIX/src/ui/dist/index.html ]; then
  if command -v npm >/dev/null; then (cd $PREFIX/src/ui && npm ci --no-audit --no-fund && npm run build);
  else echo "!! ui/dist missing and npm not installed: copy a built ui/dist from the release package"; fi
fi
mkdir -p /etc/reconix/brand   # put the official logo here as logo.svg
grep -q RECONIX_UI_DIR /etc/reconix/reconix.env 2>/dev/null || echo "RECONIX_UI_DIR=$PREFIX/src/ui/dist" >> /etc/reconix/reconix.env.ui

echo ">> JDBC drivers (edit list for your sources)"
cd $JARS
curl -fsSLO https://repo1.maven.org/maven2/org/postgresql/postgresql/42.7.4/postgresql-42.7.4.jar
curl -fsSLO https://repo1.maven.org/maven2/com/oracle/database/jdbc/ojdbc11/23.5.0.24.07/ojdbc11-23.5.0.24.07.jar
curl -fsSLO https://repo1.maven.org/maven2/com/microsoft/sqlserver/mssql-jdbc/12.8.1.jre11/mssql-jdbc-12.8.1.jre11.jar

echo ">> config"
[ -f /etc/reconix/reconix.env ] || cp $PREFIX/src/.env.example /etc/reconix/reconix.env
if [ -f /etc/reconix/reconix.env.ui ]; then cat /etc/reconix/reconix.env.ui >> /etc/reconix/reconix.env; rm -f /etc/reconix/reconix.env.ui; fi
chmod 640 /etc/reconix/reconix.env && chown root:reconix /etc/reconix/reconix.env
chown -R reconix:reconix $PREFIX /var/log/reconix /data/reconix

echo ">> systemd"
cp $PREFIX/src/deploy/onprem/systemd/*.service /etc/systemd/system/
systemctl daemon-reload
echo
echo "Edit /etc/reconix/reconix.env (DB, Spark master, driver host, Kafka, SMTP, AI key), then:"
echo "  sudo -u reconix $PREFIX/venv/bin/reconix db init"
echo "  systemctl enable --now reconix-api reconix-worker"
