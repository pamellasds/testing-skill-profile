# GitSkills

Utilitários para filtrar e preparar dados do dataset GitSkills. O CLI aceita subcomandos para que novas etapas de tratamento possam reutilizar os módulos em `gitskills`.

## Instalar o ambiente

Com `uv` instalado, sincronize o ambiente e instale o projeto com:

```bash
make install
```

Esse alvo executa `uv sync`, que instala o projeto e registra o comando `gitskills` no ambiente virtual. Os demais alvos usam `uv run` para executar o CLI nesse ambiente.

## Extrair skills de blockchain/Web3

```bash
make extract-blockchain
```

Por padrão, o comando lê `data/agent_skills_release.db`, usa `config/termos_dominio.json` e grava `data/blockchain_skills.db`. Ele processa apenas registros `dedup_primary = 1` e seleciona os que têm ao menos um termo forte ou dois termos fracos distintos em nome, descrição ou conteúdo.

Para informar caminhos diferentes:

```bash
make extract-blockchain ARGS="\
  --db data/agent_skills_release.db \
  --terms config/termos_dominio.json \
  --output data/blockchain_skills.db"
```

O resultado mantém os campos da tabela `artifacts` e inclui `blockchain_filter_matches`, com os termos que justificaram cada seleção. O comando não substitui uma saída existente a menos que seja chamado com `--overwrite`.

`make help` lista os alvos disponíveis e `make test` executa os testes com `uv`.

## Extrair skills relacionadas a testes

```bash
make extract-testing
```

Por padrão, o comando lê `data/blockchain_skills.db`, usa `config/testing_terms.json` e grava `data/testing_skills.db`. Ele processa registros `dedup_primary = 1` e seleciona as skills que correspondem a pelo menos um padrão, nos campos de nome, descrição ou conteúdo. Cada skill é classificada em todas as categorias correspondentes.

Para informar caminhos diferentes:

```bash
make extract-testing ARGS="\
  --db data/blockchain_skills.db \
  --terms config/testing_terms.json \
  --output data/testing_skills.db"
```

O resultado mantém os campos da tabela `artifacts` e inclui `testing_filter_matches`, com os grupos, categorias e padrões que justificaram cada seleção. O comando mostra o progresso por lote e não substitui uma saída existente a menos que seja chamado com `--overwrite`.
