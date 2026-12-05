#!/bin/sh
# Default spark.jars to every bundled jar, unless the deployment sets RECONIX_SPARK_JARS explicitly.
if [ -z "${RECONIX_SPARK_JARS:-}" ] && [ -f /opt/reconix/jars.list ]; then
  export RECONIX_SPARK_JARS="$(cat /opt/reconix/jars.list)"
fi
exec reconix "$@"
