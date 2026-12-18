# Relatório do FareWatch Scraper

Data: 18/12/2026. Horários de Brasília.

## Situação

O scraper abre o navegador e lê tarifas reais de dois sites, Skyscanner e Kayak. **Ainda não gravou nenhuma linha no banco**: o Docker e o WSL não estão instalados no computador, então o TimescaleDB não pôde ser iniciado. Todas as execuções abaixo foram feitas com `--dry-run`, que abre os sites e mostra os preços sem gravar.

| Critério de conclusão | Situação |
|---|---|
| Gravar linhas reais e não duplicar na mesma hora | **Não feito.** Falta o banco |
| Uma observação gravada para cada um dos 5 países | **Não feito.** Tarifas dos 5 países foram lidas, nenhuma foi gravada |
| `pytest scraper/tests` passa | Passa: 25 testes. Os 2 testes de banco foram pulados |
| V006 aplicada duas vezes | **Parcial.** Aplicada uma vez no CI, sem erro. Ver a seção 4 |
| Views de análise retornam linhas | **Não feito.** Falta o banco |
| Nada alterado fora do escopo | Sim: `scraper/`, `V006__scrape.sql` e `Makefile` |

**Antes de agendar, leia a seção 5.** Os termos do Skyscanner e do Kayak proíbem coleta automatizada.

## 1. O que foi construído

```
scraper/
  README.md            instalação, uso e agendamento
  config.toml          origens, aeroportos, pausas e limites
  requirements.txt     playwright, psycopg[binary], pytest
  cli.py               comandos run e status
  planner.py           rodízio das buscas
  runner.py            navegador, pausas e parada por site
  db.py                gravação no schema scrape
  models.py, config.py
  sites/               base.py, skyscanner.py, kayak.py, google_flights.py
  tests/               testes e fixtures capturadas dos sites
  docs/                este relatório e screenshots/
  data/failed/         páginas que o parser não entendeu (fora do git)
```

Fora da pasta: `db/migrations/V006__scrape.sql` e os alvos `scrape-run`, `scrape-status` e `scrape-test` no `Makefile`.

## 2. Escolhas

**Sites**

| Site | Decisão | Motivo |
|---|---|---|
| Skyscanner | Mantido | Uma página traz o menor preço por dia de até 12 meses, só ida, em BRL. Só funcionou com a janela visível (`--headed`) e pede CAPTCHA depois de uma ou duas buscas |
| Kayak | Mantido | As páginas públicas de rota trazem até 10 tarifas reais só de ida, com companhia, paradas, duração e a hora em que o preço foi visto. Funciona sem janela |
| Google Flights | Desligado por padrão | O formulário funcionou, mas o calendário respondeu com erro interno (código 13) em vez de preços. Depois de cerca de 12 visitas, passou a pedir CAPTCHA |
| Momondo | Descartado | Mostra as mesmas tarifas do Kayak (mesma empresa) |
| Decolar | Descartado | HTTP 403 na única tentativa |
| Trip.com | Descartado | Abre bem, mas a página de rota mostra só uma tarifa de ida, por cidade e não por aeroporto |

- **Parser do Google:** foi escrito para um formato de resposta que não pude conferir com uma resposta real. Se o formato for outro, a busca termina em `parse_error` e nada é gravado.
- **Calendário do Kayak:** não é usado, porque traz preços de ida e volta estimados por um modelo.
- **Origens e aeroportos:** as 9 origens e os 22 destinos do pedido, em `config.toml`. A cidade mais barata é calculada em SQL.
- **Datas:** uma página já cobre vários meses. Por isso o rodízio é por rota, e o mês muda a cada volta completa.
- **Rodízio:** os países se alternam, e cada execução começa por um país diferente. Isso importa porque o Skyscanner costuma parar logo no começo.
- **`observed_at` é o início da hora:** o TimescaleDB exige a coluna de partição na chave única. Com a hora cheia nessa coluna, o próprio banco recusa duplicatas. O instante exato fica em `captured_at`.
- **Coluna extra `quoted_at`:** guarda quando o site viu o preço. As tarifas do Kayak podem ter vários dias, e contar a hora da leitura como hora da compra estragaria a sua análise. As views de dia, hora e antecedência usam `quoted_at` quando ele existe e contam cada cotação uma vez.
- **Índice de preço nas views:** além do mínimo, elas comparam cada preço com a média do mesmo voo. O mínimo sozinho depende de quais rotas foram buscadas.
- **`--dry-run`:** abre os sites e mostra os preços, mas não grava.
- **Agendamento:** a cada 4 horas, com atraso de 0 a 30 minutos. As instruções estão no `README.md` e nada foi instalado.
- **Dependências:** só as três aprovadas.

## 3. Execuções reais

Todas em 18/12/2026, com `--dry-run`, portanto com 0 linhas gravadas.

| Hora | Site | Janela | Buscas | Resultado |
|---|---|---|---|---|
| 09:38 | Skyscanner | visível | 3 | 1 ok (132 tarifas), 2 CAPTCHA, site interrompido |
| 09:38 | Kayak | visível | 3 | 3 ok (21 tarifas) |
| 09:39 | Kayak | oculta | 5 | 2 ok (15 tarifas), 2 vazias, 1 erro de leitura, site interrompido |
| 09:40 | Google Flights | visível | 1 | CAPTCHA |
| 09:41 | Kayak | oculta | 4 | 4 ok (30 tarifas) |

O erro de leitura (BSB-MRS) foi uma oferta sem data na página. O parser agora ignora esse caso, com teste.

Menor tarifa só de ida vista por país nessas execuções. Vem da saída do programa, não de uma consulta ao banco, e cobre só as rotas buscadas:

| País | Rota | Partida | Preço | Site |
|---|---|---|---|---|
| Portugal | GIG-LIS | 02/03/2027 | R$ 2.079,37 | Kayak |
| Portugal | POA-LIS | 23/02/2027 | R$ 2.079,37 | Kayak |
| França | VCP-CDG | 21/02/2027 | R$ 2.316,18 | Kayak |
| Espanha | CNF-BCN | 15/02/2027 | R$ 2.628,09 | Kayak |
| Itália | VCP-NAP | 07/04/2027 | R$ 3.287,72 | Kayak |
| China | GRU-CAN | 18/05/2027 | R$ 3.677,99 | Skyscanner |

Antes dessas execuções, abri páginas dos sites com scripts de teste para descobrir o que cada um mostrava. Nessa fase o Skyscanner pediu CAPTCHA nas 2 tentativas sem janela e abriu na tentativa com janela.

## 4. Testes e migração

```
pytest scraper/tests
25 passed, 2 skipped
```

Os 2 pulados verificam no banco a regra de não duplicar e as colunas geradas. Eles rodam sozinhos quando o stack estiver no ar e desfazem o que gravam.

Migração: o CI do repositório sobe o stack real (TimescaleDB 2.32.3, Postgres 17) e aplicou a V006 sem erro ([execução](https://github.com/Gustafranca/FareWatch/actions/runs/50297818427)):

```
skip   V006__scrape (already applied)
PASS  db.migration.V006__scrape
PASS  db.hypertables   4/4, incluindo scrape.fare_observation
FAIL  db.tables        23/26, missing ['scrape.fare_observation', 'scrape.run', 'scrape.search']
```

- **O CI está vermelho por causa do `db.tables`.** As tabelas são criadas. O teste lê os nomes nas migrações, mas só procura nos schemas `raw`, `core` e `ops`. A correção é incluir `'scrape'` na linha 77 de `.claude/skills/validate-db/check.py`. Não fiz a mudança porque esse arquivo está fora do escopo que você definiu.
- **Aplicar duas vezes ainda não está provado.** Na segunda passada o `migrate.sh` pulou a V006, porque já estava registrada. Falta executar o arquivo SQL duas vezes.
- O CI não executa o scraper nem `scraper/tests`.

## 5. Riscos

- **Termos de uso.** Os [termos do Skyscanner](https://www.skyscanner.net/terms-of-service) proíbem robôs não autorizados, e os [do Kayak](https://www.kayak.com/terms-of-use) proíbem raspar dados sem permissão por escrito. Os [do Google](https://policies.google.com/terms?hl=en-US) proíbem acesso automatizado que contrarie o `robots.txt`. Li resumos de busca, não os textos completos.
- **`robots.txt`.** O do Skyscanner bloqueia `/transporte/`, que é a página usada aqui. No do Kayak não encontrei regra contra `/voos/`. O do Google bloqueia a página de resultados, não a página inicial.
- **Bloqueio da sua conexão.** Google e Skyscanner já pediram CAPTCHA hoje a partir da sua rede. Você pode ver CAPTCHA ao usar esses sites normalmente por algum tempo.
- **Poucos dados do Skyscanner.** Espere cerca de uma rota por execução.
- **Paradas cedo no Kayak.** Rotas pequenas não têm página ou tarifa, e a regra de parar após 2 resultados vazios seguidos encerra o site cedo. Aconteceu na execução das 09:39.
- **Preços não são ao vivo.** Os dois sites mostram preços vistos por usuários há horas ou dias. Confirme antes de comprar.
- **Mudança de layout.** A busca vira `parse_error` e a página fica em `data/failed/`. O `README.md` explica como corrigir.

## 6. Próximos passos

1. Instalar WSL e Docker, subir o stack, aplicar a V006 duas vezes e fazer a primeira gravação real.
2. Decidir se "sem tarifa para esta rota" deve continuar contando para interromper o site.
3. Avaliar fontes autorizadas, como uma API com mais cota, no lugar dos sites que proíbem coleta.
4. Unir `scrape` às tabelas da API depois de algumas semanas de dados. VPN fica como trabalho futuro.
5. Modelar preço por antecedência, dia e hora com o índice por voo, quando houver várias cotações por voo.
