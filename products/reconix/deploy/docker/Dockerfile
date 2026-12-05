# Reconix image: web console + API + worker + run executor (Spark driver).
#   docker build -f deploy/docker/Dockerfile --build-arg SPARK_VERSION=3.5.3 -t reconix:1.1.0 .
# SPARK_VERSION MUST equal the version of your standalone Spark cluster.

# ---------------------------------------------------------------- 1) web console
FROM node:22-alpine AS ui
WORKDIR /ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui/ ./
RUN npm run build

# ---------------------------------------------------------------- 2) runtime
ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim-bookworm

ARG SPARK_VERSION=3.5.3
ARG SCALA=2.12
ARG HADOOP_VERSION=3.3.4
ARG AWS_SDK_BUNDLE=1.12.262
ARG POSTGRES_JDBC=42.7.4
ARG ORACLE_JDBC=23.5.0.24.07
ARG MSSQL_JDBC=12.8.1.jre11
ARG MYSQL_JDBC=9.0.0
ARG GCS_CONNECTOR=hadoop3-2.2.22
ARG MONGO_SPARK=10.4.0
ARG KAFKA_CLIENTS=3.4.1

ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 RECONIX_LOG_DIR=/var/log/reconix RECONIX_UI_DIR=/opt/reconix/ui

RUN apt-get update && apt-get install -y --no-install-recommends \
      openjdk-17-jre-headless curl ca-certificates tini procps libpq5 openssh-client \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/reconix
COPY pyproject.toml README.md ./
COPY reconix ./reconix
COPY examples ./examples
RUN pip install "pyspark==${SPARK_VERSION}" ".[postgres,connectors]" \
    && python -c "import pyspark, reconix; print('pyspark', pyspark.__version__, 'reconix', reconix.__version__)"
COPY --from=ui /ui/dist /opt/reconix/ui

# Spark-side jars, shipped to executors via spark.jars: JDBC drivers + object storage + Kafka + MongoDB.
# Air-gapped sites: pre-download these into deploy/docker/jars/ and replace this RUN with a COPY.
RUN set -eux; mkdir -p /opt/reconix/jars; cd /opt/reconix/jars; M=https://repo1.maven.org/maven2; \
    curl -fsSLO $M/org/postgresql/postgresql/${POSTGRES_JDBC}/postgresql-${POSTGRES_JDBC}.jar; \
    curl -fsSLO $M/com/oracle/database/jdbc/ojdbc11/${ORACLE_JDBC}/ojdbc11-${ORACLE_JDBC}.jar; \
    curl -fsSLO $M/com/microsoft/sqlserver/mssql-jdbc/${MSSQL_JDBC}/mssql-jdbc-${MSSQL_JDBC}.jar; \
    curl -fsSLO $M/com/mysql/mysql-connector-j/${MYSQL_JDBC}/mysql-connector-j-${MYSQL_JDBC}.jar; \
    curl -fsSLO $M/org/apache/hadoop/hadoop-aws/${HADOOP_VERSION}/hadoop-aws-${HADOOP_VERSION}.jar; \
    curl -fsSLO $M/com/amazonaws/aws-java-sdk-bundle/${AWS_SDK_BUNDLE}/aws-java-sdk-bundle-${AWS_SDK_BUNDLE}.jar; \
    curl -fsSLO $M/org/apache/hadoop/hadoop-azure/${HADOOP_VERSION}/hadoop-azure-${HADOOP_VERSION}.jar; \
    curl -fsSLO $M/org/apache/hadoop/thirdparty/hadoop-shaded-guava/1.1.1/hadoop-shaded-guava-1.1.1.jar; \
    curl -fsSLO $M/com/google/cloud/bigdataoss/gcs-connector/${GCS_CONNECTOR}/gcs-connector-${GCS_CONNECTOR}-shaded.jar; \
    curl -fsSLO $M/org/apache/spark/spark-sql-kafka-0-10_${SCALA}/${SPARK_VERSION}/spark-sql-kafka-0-10_${SCALA}-${SPARK_VERSION}.jar; \
    curl -fsSLO $M/org/apache/spark/spark-token-provider-kafka-0-10_${SCALA}/${SPARK_VERSION}/spark-token-provider-kafka-0-10_${SCALA}-${SPARK_VERSION}.jar; \
    curl -fsSLO $M/org/apache/kafka/kafka-clients/${KAFKA_CLIENTS}/kafka-clients-${KAFKA_CLIENTS}.jar; \
    curl -fsSLO $M/org/apache/commons/commons-pool2/2.11.1/commons-pool2-2.11.1.jar; \
    curl -fsSLO $M/org/mongodb/spark/mongo-spark-connector_${SCALA}/${MONGO_SPARK}/mongo-spark-connector_${SCALA}-${MONGO_SPARK}.jar; \
    curl -fsSLO $M/org/mongodb/mongodb-driver-sync/5.1.4/mongodb-driver-sync-5.1.4.jar; \
    curl -fsSLO $M/org/mongodb/mongodb-driver-core/5.1.4/mongodb-driver-core-5.1.4.jar; \
    curl -fsSLO $M/org/mongodb/bson/5.1.4/bson-5.1.4.jar; \
    ls -1 /opt/reconix/jars | sed 's|^|/opt/reconix/jars/|' | paste -sd, > /opt/reconix/jars.list

# every jar in /opt/reconix/jars goes to spark.jars (entrypoint reads jars.list unless RECONIX_SPARK_JARS is set)
COPY deploy/docker/entrypoint.sh /usr/local/bin/reconix-entrypoint
RUN chmod +x /usr/local/bin/reconix-entrypoint \
    && useradd -r -u 10001 -g root reconix && mkdir -p /var/log/reconix /data/reconix /opt/reconix/brand \
    && chown -R 10001:0 /var/log/reconix /data/reconix /opt/reconix && chmod -R g=u /var/log/reconix /data/reconix
USER 10001

EXPOSE 8080 7078 7079
ENTRYPOINT ["/usr/bin/tini", "--", "reconix-entrypoint"]
CMD ["api"]
HEALTHCHECK --interval=30s --timeout=5s CMD curl -fs http://localhost:8080/health || exit 1
