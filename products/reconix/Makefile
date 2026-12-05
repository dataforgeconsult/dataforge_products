SPARK_VERSION ?= 3.5.3
IMAGE ?= registry.example.com/reconix:1.0.0

install:        ## dev install
	pip install -e ".[dev,postgres]" "pyspark==$(SPARK_VERSION)"
test:           ## run tests on local Spark
	pytest -q
sample:         ## generate sample data + run the example recon inline (local Spark, SQLite)
	python examples/data/generate.py --out examples/data --date 2026-11-05
	RECONIX_SPARK_MASTER_URL='local[4]' RECONIX_CHECKPOINT_DIR=/tmp/reconix/ckpt \
	  reconix run examples/configs/card_settlement.yaml -p run_date=2026-11-05 --inline
image:          ## build container image
	docker build -f deploy/docker/Dockerfile --build-arg SPARK_VERSION=$(SPARK_VERSION) -t $(IMAGE) .
spark-image:
	docker build -f deploy/docker/Dockerfile.spark --build-arg SPARK_VERSION=$(SPARK_VERSION) -t reconix-spark:$(SPARK_VERSION) .
up:             ## full local stack
	cd deploy/docker && docker compose up -d --build
k8s:            ## deploy kustomize base
	kubectl apply -k deploy/k8s/base
openapi:        ## refresh docs/openapi.json
	python -c "import json; from reconix.api.app import app; json.dump(app.openapi(), open('docs/openapi.json','w'), indent=2)"
.PHONY: install test sample image spark-image up k8s openapi
