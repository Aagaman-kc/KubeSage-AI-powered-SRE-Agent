.PHONY: cluster-up cluster-down build-payment load-payment deploy-app clean

CLUSTER_NAME ?= kubesage
IMAGE_TAG    ?= 0.1.0
PAYMENT_IMG  ?= kubesage/payment-service:$(IMAGE_TAG)

cluster-up:
	kind create cluster --config infra/kind/kind-config.yaml --name $(CLUSTER_NAME)

cluster-down:
	kind delete cluster --name $(CLUSTER_NAME)

build-payment:
	docker build -t $(PAYMENT_IMG) services/payment-service

load-payment:
	kind load docker-image $(PAYMENT_IMG) --name $(CLUSTER_NAME)

deploy-app:
	kubectl apply -f infra/k8s/app/

clean: cluster-down