UV ?= uv
PYTHON ?= python
ARGS ?=

.PHONY: help install extract-blockchain extract-testing test

help:
	@printf '%s\n' \
	  'Targets disponíveis:' \
	  '  make install              Sincroniza o ambiente e instala o CLI' \
	  '  make extract-blockchain  Extrai skills blockchain/Web3' \
	  '  make extract-testing    Extrai e classifica skills de testes' \
	  '  make test                Executa os testes' \
	  '' \
	  'Passe opções do CLI com ARGS, por exemplo:' \
	  '  make extract-blockchain ARGS="--overwrite"'

install:
	$(UV) sync

extract-blockchain:
	$(UV) run gitskills extract-blockchain $(ARGS)

extract-testing:
	$(UV) run gitskills extract-testing $(ARGS)

test:
	$(UV) run $(PYTHON) -m unittest discover -s tests -v
