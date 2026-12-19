# Edição Community — como foi montada / How this edition was built

Esta edição é uma **cópia curada e separada** do projeto completo (privado). Nada aqui é a árvore de trabalho original: é um recorte auditado, feito em 2026-12-19.

## O que entrou (755 arquivos)

- Módulos de topo do pacote `novelfinder/` (parsers, config, modelos, utilitários).
- Subpacotes: `ai`, `cli`, `core`, `ingestion`, `catalog`, `pipeline`, `process`, `queue`, `research`, `resources`, `security` (partes desacopladas), `storage`, `subtitle`, `tools` (seleção), `transcript`, `translation`, `ui`, `verification`, `visual`.
- De `novelfinder/services` (o núcleo de serviços): apenas os módulos dos domínios Community — pesquisa, tradução local, legendas, transcrição, OCR, idiomas, fontes e utilitários locais.
- `pyproject.toml` (configuração de ferramentas), este documento, README bilíngue e LICENSE (MIT).

## O que ficou de fora

- **Subpacotes inteiros**: `dubbing` (dublagem), `publishing` (publicação), `billing`, `governance`, `control`, `ops`, `memory`, `observability`, `policies`, `retention`, `adult`, `v11_architecture`.
- **157 módulos de serviços** ligados a recursos pagos/premium: TTS e vozes (incl. clonagem), publicação/YouTube, autonomia/agentes, provedores pagos de nuvem (tradução/IA), monetização, vendas, workers em nuvem/GPU.
- **63 módulos adicionais** acoplados aos itens acima (importavam módulos excluídos) ou ligados a credenciais/failover pago — incluindo o armazenamento de credenciais e a ferramenta de failover entre provedores pagos.
- **Tudo que não é código-fonte apresentável**: `data/` (bancos, checkpoints, estados, logs), modelos, caches, backups, mídias, amostras de terceiros, ambientes virtuais, arquivos `.env` e qualquer credencial.

## Verificações feitas antes da publicação

- **Varredura de segredos** (padrões de chaves de API, tokens, chaves privadas, JWT, atribuições de segredo e nomes de arquivo sensíveis): **0 ocorrências** na árvore final.
- **Teste de importação**: os **747 módulos Python** da edição importam com sucesso (0 falhas) no ambiente do projeto — a edição é um núcleo íntegro e autoconsistente, não um recorte quebrado.
- Nenhum banco de dados, credencial, dado de pagamento, backup ou mídia de terceiros está presente nesta árvore.
- Auditoria de segurança dedicada (frente de segurança do projeto) revisa esta edição pelo portão de publicação do projeto; achados críticos serão corrigidos em commits seguintes.

## Licença

MIT (OSI-approved) — ver [LICENSE](LICENSE). Componentes de terceiros mantêm suas licenças.
