# SDK Python da Assinafy

*Português · [Read in English](README.en.md)*

Cliente Python síncrono para a [API Assinafy](https://api.assinafy.com.br/v1/docs), com suporte a documentos, signatários, assignments, envelopes, templates, campos, contratos, equipes, webhooks e OAuth 2.1 com PKCE.

## Instalação

Requer Python 3.10+ e TLS 1.2 ou superior; prefira Python 3.15 em produção. Python não tem edição LTS; 3.10 permanece por compatibilidade.

```bash
pip install assinafy
```

## Cliente e autenticação

Use uma chave de API já criada no app Assinafy para o seu workspace, ou um token de acesso OAuth 2.1 para acessar o workspace conectado por outra pessoa.

```python
import os
from assinafy import AssinafyClient

client = AssinafyClient(
    api_key=os.environ["ASSINAFY_API_KEY"],
    account_id=os.environ["ASSINAFY_ACCOUNT_ID"],
)
```

| Modo | Enviado como | Uso |
| --- | --- | --- |
| Chave de API | `X-Api-Key` | seu próprio workspace |
| Código do signatário | `signer-access-code` na query | ações da pessoa que assina |
| OAuth 2.1 + PKCE | `Authorization: Bearer` | aplicativos de marketplace |

O cliente remove credenciais de workspace das rotas públicas e de signatário; no OAuth userinfo, remove a chave de API e mantém o bearer explícito. URLs não loopback devem usar HTTPS. O cliente compartilha um pool de conexões; use `with` ou chame `close()`.

## Fluxo completo de assinatura

O atalho `upload_and_request_signatures()` envia o PDF, cria signatários, espera o processamento e solicita assinaturas virtuais. As etapas não são transacionais: em caso de falha, `AssinafyError.context` contém os IDs já criados. Para controlar métodos, respostas e custos, use os recursos:

```python
from uuid import uuid4

document = client.documents.upload({"file_path": "./contrato.pdf"})
document = client.documents.wait_until_ready(document["id"])
signer = client.signers.create({
    "full_name": "Pessoa Exemplo",
    "email": "signer@example.com",
})
request = {
    "method": "virtual",
    "signers": [{
        "id": signer["id"],
        "verification_method": "Email",
        "notification_methods": ["Email"],
        "step": 1,
    }],
}
# Inclua aqui as opções de aprovação e transferência, se necessário.
estimate = client.assignments.estimate_cost(document["id"], request)
if not estimate["has_sufficient_resources"]:
    raise RuntimeError("Saldo insuficiente para solicitar assinaturas")
request["message"] = "Por favor, assine o documento."
request["max_total_credits"] = estimate["total_credits"]
request["require_signature_image"] = True
key = str(uuid4())  # Salve a chave com o ID do documento antes do envio.
assignment = client.assignments.create(document["id"], request, idempotency_key=key)
```

Use chaves em ASCII imprimível, sem espaços no início ou no fim. `idempotency_key=` também recupera a criação de envelopes, documentos por template, uploads, signatários, campos, etiquetas, equipes e workspaces.

Se perder a resposta, repita `assignments.create()` com a mesma chave e o mesmo documento. A API devolve o assignment atual sem reenviar convites nem cobrar novamente. A chave diferencia maiúsculas de minúsculas e não expira. Em caso de `409 IdempotencyKeyInUse`, aguarde a primeira chamada terminar. Com OAuth, a recuperação exige `documents:read` além de `documents:write`. Sem chave válida, consulte o documento antes de tentar de novo.

O upload aceita PDF, DOC, DOCX e ODT (convertidos para PDF) de até 25 MB. Para interromper a coleta e manter o documento e o histórico, use `client.documents.cancel(document["id"])`. O assignment aceita `copy_receiver_ids` (signatários que só recebem a cópia assinada) e `reminder` (`"daily"` ou `"weekly"`, recurso do plano).

Se a mesma pessoa assinar em duas capacidades, repita o ID exato em `signers` com dois valores diferentes de `sign_as`, como `"Buyer"` e `"Witness"`. Use os mesmos métodos, passo e configuração de incorporação nas duas entradas. A pessoa recebe um convite e assina uma vez. Em `collect`, informe `sign_as` em cada campo dessa pessoa e inclua pelo menos um campo por capacidade.

### Signatários ocultos entre si

Em planos pagos, inclua `"hide_signers": True` na criação para que as mensagens, a página de assinatura e a cópia certificada de cada signatário não revelem os demais signatários, aprovadores ou destinatários de cópia. O remetente continua identificado e o texto do documento não muda. Aprovadores e destinatários de cópia ainda recebem o documento completo, e quem acompanha o documento é avisado de quem recusou, mesmo que também o assine. Com `"hide_signer_count": True`, a quantidade também fica oculta. Vale para assignments, envelopes, agendamentos e templates, sem certificado digital.

### Aprovação e troca de signatário

Em planos pagos, inclua em `request` as opções desejadas **antes de estimar o custo**. O documento precisa de pelo menos um signatário. Cada aprovador usa `Email` (padrão) ou `Whatsapp`. Todos precisam aprovar antes da primeira assinatura.

```python
request["approvers"] = [{"id": approver_id, "verification_method": "Email"}]
request["allow_handoff"] = True
```

Após verificar o código da pessoa, consulte `public_client.signers.workflow(signer_access_code)`. Se `role` for `"approver"`, ofereça a opção de aprovar com `signers.approve(signer_access_code, scrolled_to_end=chegou_ao_fim)` ou recusar com `assignments.decline(document_id, assignment_id, motivo, signer_access_code)`. A aprovação não assina o documento. A recusa encerra o fluxo.

Se `role` for `"signer"` e `handoff` estiver disponível, a pessoa pode transferir as pendências uma vez. Confirme os documentos e o destinatário antes de chamar `signers.handoff()`. A transferência invalida os links antigos. Em envelopes, `allow_handoff` vale para todos os documentos elegíveis ainda pendentes.

O remetente pode consultar `client.assignments.preview_replacement(document_id, signer_id)` e escolher outro contato com `client.assignments.replace_signer()`. Preserve a ordem dos documentos e limite os créditos. Em caso de `409`, consulte as pendências novamente e peça nova confirmação. Veja [exemplos de transferência e substituição](README.en.md#approval-handoff-and-replacement).

### Verificação e notificação

| `verification_method` | Notificação | Requisitos |
| --- | --- | --- |
| `Email` | `Email` | e-mail do signatário |
| `Whatsapp` | `Whatsapp` | telefone WhatsApp e disponibilidade no plano |
| `IdDocumentFaceMatchBasic` | `Email` ou `Whatsapp` | CPF, recurso biométrico e consentimento explícito |
| `DigitalCertificate` | `Email` ou `Whatsapp` | CPF/CNPJ, recurso de certificado e assignment virtual |

Sem métodos informados, a API usa e-mail. Certificado digital aceita A1/A3 ICP-Brasil, exige que o signatário fique sozinho no passo e produz o artefato PAdES. Biometria usa uma captura hospedada; a URL retornada é uma credencial e não deve ser registrada.

No fluxo biométrico, consulte `signers.identity_verification(code)` e inicie `signers.start_identity_verification(code, consent=True)` somente após obter consentimento. O workspace consulta a evidência com `assignments.identity_verification()` e conclui a análise com `assignments.review_identity_verification()`.

O signatário recebe o convite e informa o código de verificação. Use o código de acesso da sessão apenas no fluxo do signatário. Ele é diferente do código de verificação. O link de convite não fornece acesso direto ao documento. Para A1/A3, use a página da Assinafy. Para o fluxo virtual por e-mail do exemplo, use o código abaixo após o consentimento do signatário.

### Imagem da assinatura e rolagem

O exemplo exige uma imagem na assinatura virtual. Defina `require_signature_image` na criação, após a estimativa. Se a pessoa já tiver uma assinatura salva, poderá usá-la. Se faltar a imagem, a assinatura individual ou em lote retorna `400 SignatureMissing`. Peça à pessoa que forneça uma imagem PNG ou JPEG antes de tentar novamente.

O mesmo campo vale para envios agendados, para `options` de documentos criados por template e para o envelope inteiro, inclusive documentos adicionados depois. A opção não altera o preço. Omitir o campo, usar `False` ou `None` mantém o comportamento padrão. O certificado digital dispensa a imagem.

Para exigir a rolagem até o fim, envie `"require_scroll_to_end": True` no corpo do assignment imediato ou agendado. A interface inicia `chegou_ao_fim` com `False` e só muda para `True` quando o signatário alcança o fim do documento. Em `signer_documents.sign_multiple()`, a declaração vale para todos os documentos. Se faltar uma declaração obrigatória, a API retorna `400 ScrollToEndRequired`.

```python
# A interface coleta os códigos, a imagem PNG e a confirmação da rolagem.
with AssinafyClient() as public_client:
    public_client.signers.verify_code(signer_access_code, verification_code)
    public_client.signers.confirm_data(document["id"], signer_access_code, {
        "email": "signer@example.com", "has_accepted_terms": True,
    })
    view = public_client.assignments.get_for_signer(
        signer_access_code, expand="require_scroll_to_end"
    )
    if view.get("require_scroll_to_end") and not chegou_ao_fim:
        raise ValueError("Percorra o documento até o fim antes de assinar")
    if assinatura_png is not None:  # Envie somente se a pessoa fornecer outra imagem.
        public_client.signers.upload_signature(signer_access_code, assinatura_png)
    signed = public_client.assignments.sign(
        view["id"], view["assignment"]["id"], [], signer_access_code,
        scrolled_to_end=chegou_ao_fim,
    )
```

O signatário pode alterar o idioma com `signers.set_language(code, "en")` ou interromper lembretes com `signers.stop_reminders(code)`. Uma pessoa com e-mail confirmado pode assinar pelo aplicativo sem gerar `signer_email_verified`. Acompanhe a assinatura pelo evento `signer_signed_document`. A certificação é assíncrona. Quando o servidor receber o evento `document_ready` e validar o webhook, consulte o documento pelo ID salvo no envio.

```python
status = client.documents.get(document["id"])
if status["status"] == "certificated":
    pdf = client.documents.download(document["id"], "certificated")
```

Em `client.documents.search({"expand": "awaiting_certification"})`, o valor `True` indica que todos já assinaram e a certificação ainda não começou. O status continua `pending_signature`. Em `signer_documents.list()`, `is_readable` indica se a sessão permite a leitura. Uma análise de identidade em andamento pode permitir leitura antes da aprovação.

A busca de documentos do signatário aceita os mesmos filtros e a mesma paginação da lista. A resposta compacta omite `assignment` e `pages`. Use `search_as_workspace()` com a chave ou o token do workspace. Na sessão do signatário, use `search(signer_id, signer_access_code, "contrato", params=filtros)`. A API ignora `tags` nessa sessão.

```python
filtros = {"status": "pending_signature,certificated", "method": "virtual",
           "sort": "-updated_at", "page": 1, "per_page": 20}
resultados = client.signer_documents.search_as_workspace(
    signer["id"], "contrato", params=filtros
)
```

### Campos de preenchimento

Para `method="collect"`, crie as definições antes do envio e posicione os campos nas páginas em `entries`. Veja o [exemplo de posicionamento](README.en.md#4-request-the-signatures).

```python
plan = client.fields.create({
    "name": "Plano", "type": "choice", "choices": ["Mensal", "Anual"],
    "display": "radio", "is_required": True, "is_active": True,
})
check = client.fields.create({"name": "Confirmo", "type": "checkbox"})
client.fields.update(plan["id"], {"display": None})  # menu
```

Em `assignments.sign()`, cada item inclui `itemId`, `fieldId` e `pageId`. Envie em `value` a opção exata oferecida no item, um booleano para `checkbox` ou um número para `number`. Um item opcional aceita `None` ou a omissão de `value`. O signatário precisa das imagens `signature` e `initial` antes de assinar, mesmo sem campo de rubrica.

## Retenção de documentos

O proprietário pode consultar os documentos ocultos em qualquer plano e restaurá-los antes do início da exclusão definitiva. Aplicativos OAuth não têm acesso a essas operações.

```python
page = client.documents.list_hidden({"page": 1, "per_page": 20})
for item in page["data"]:
    if item["id"] == document_id_to_restore:
        restored = client.documents.restore_hidden(item["id"])
        break
```

Nos planos elegíveis, consulte `client.accounts.document_retention()` e `client.documents.retention(document_id)`. Para preservar um documento de forma permanente, use `client.documents.keep(document_id)`. A restauração também o protege de futuras exclusões por retenção.

**A política vale também para documentos já finalizados.** `client.accounts.update_document_retention("P12M")` define 12 meses. Os períodos aceitos são `P3M`, `P6M`, `P12M`, `P24M` e `P60M`. Os proprietários recebem aviso sete dias antes da ocultação. A exclusão definitiva ocorre 30 dias depois. Passar `None` desativa a política, mas os documentos já ocultos ainda precisam ser restaurados. Consulte [prazos e exceções](README.en.md#document-retention).

## Templates e contratos

Crie documentos a partir de um template e espere o processamento antes de usar as páginas:

```python
document = client.documents.create_from_template(
    template_id,
    [{"role_id": "role-id", "email": "signer@example.com", "name": "Pessoa Exemplo"}],
    {"name": "Contrato de exemplo"},
)
document = client.documents.wait_until_ready(document["id"])
```

Para mover um template, use `client.templates.move_to_team(template_id, team_id)` (OAuth `templates:write`). Os documentos futuros herdam a equipe. Os anteriores mantêm sua visibilidade. Em templates e envelopes, cada signatário pode receber uma capacidade com `sign_as`.

Use `idempotency_key=` para recuperar a criação de um documento a partir de template após resposta perdida. Templates criam assignments de forma assíncrona: aguarde `assignment_created` antes de acessá-los; `wait_until_ready()` espera apenas a renderização.

`client.contracts` lista, lê e atualiza termos, relaciona instrumentos, renova e encerra contratos em todos os planos padrão, inclusive o gratuito. Escritas aceitam `updated_at` para impedir a sobrescrita de uma versão mais recente.

## Envelopes e assinatura dentro do aplicativo

Como alternativa aos assignments individuais, envie até 20 documentos processados e ainda sem assignment aos mesmos signatários; cada documento mantém sua assinatura, status e certificado:

```python
payload = {"name": "Contrato e anexos", "signers": [{"id": signer["id"]}],
           "documents": [{"id": unassigned_document_id, "signer_ids": [signer["id"]]}]}
cost = client.envelopes.estimate_cost(payload)
if not cost["has_sufficient_resources"]:
    raise RuntimeError("Saldo insuficiente para enviar o envelope")
payload["max_total_credits"] = cost["total_credits"]
envelope = client.envelopes.create(payload, idempotency_key="pedido-exemplo-001")
```

Use uma chave nova por envelope; reutilize-a somente para recuperar a mesma criação. O recurso também lista, atualiza, cancela, remove/adiciona documentos, reenvia convites e baixa ZIPs. Certificado digital fica sozinho em cada documento; envelopes não aceitam passos de assinatura.

Para incorporar e-mail/WhatsApp, configure `accounts.add_embed_origin("https://app.example.com")`, adicione `"embedded": True` à entrada do signatário no assignment e use `assignments.create_embed_session(document_id, assignment_id, signer_id)`. Carregue `url` no iframe em até cinco minutos; cada abertura exige uma sessão nova. `embed.exchange()` pertence à página incorporada e consome o token. Origens e sessões exigem o recurso Embed; nunca exponha a chave do workspace ao navegador.

## Agendamentos e acompanhamento

Para agendar em outro documento ainda sem assignment, use uma data futura.

```python
from datetime import datetime, timedelta, timezone

send_at = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
scheduled = client.scheduled_sends.create_assignment(
    unassigned_document_id, {**request, "send_at": send_at}
)
```

`create_envelope()` recebe o corpo do envelope mais `send_at`. Use uma data de uma hora a 90 dias no futuro. `list()`, `cancel()` e `send()` acompanham, cancelam ou enviam agora. O agendamento exige plano pago ou contrato ativo. Nenhum crédito é reservado ao agendar.

`sign_as="Witness"` na entrada do signatário define a capacidade impressa no certificado; leia-a com `documents.signer_capacities()`. `documents.notification_history()` informa entrega/abertura. `documents.set_watchers(id, [signer_id])` define contatos que recebem aviso ao concluir, recusar ou expirar, sem acesso ao documento. Veja [o fluxo detalhado](README.en.md#scheduled-sends-and-document-follow-up). Com o recurso Teams do plano, `client.teams` cria equipes e membros; `documents.upload(..., team_id=...)`, `documents.move_to_team()` e `envelopes.move_to_team()` definem quem vê cada arquivo.

## OAuth 2.1 para marketplace

Registre a aplicação e os redirect URIs na Assinafy. Guarde cada transação no servidor e consuma-a uma única vez:

```python
oauth = client.oauth(
    os.environ["ASSINAFY_CLIENT_ID"],
    os.environ.get("ASSINAFY_CLIENT_SECRET"),
)
transaction = oauth.start_authorization(
    "https://app.example.com/oauth/callback",
    ["documents:read", "documents:write", "offline_access"],
)
# Salve transaction na sessão autenticada e redirecione para authorization_url.
authorization_url = transaction["authorization_url"]

# No callback, use a query já analisada pelo framework.
code = oauth.handle_callback(callback_query, transaction)
tokens = oauth.exchange_code(code, transaction)
with AssinafyClient(token=tokens["access_token"]) as connected:
    workspace = connected.accounts.list()[0]
    page = connected.documents.list(account_id=workspace["id"])
```

PKCE S256, `state` e `iss` são obrigatórios. O código expira rapidamente e é de uso único. Na renovação, omita `resource` ou repita a origem HTTPS usada na autorização. Cada refresh token também é de uso único; substitua-o atomicamente pelo novo valor retornado:

```python
# Sob bloqueio exclusivo da conexão, leia o token atual e salve o novo par.
new_tokens = oauth.refresh(tokens["refresh_token"])
# Ao desconectar, revogue o refresh token mais recente.
oauth.revoke(new_tokens["refresh_token"], token_type_hint="refresh_token")
```

Não repita automaticamente trocas ou renovações após erro de rede: a requisição pode ter sido aceita. Segredos, tokens, códigos e a transação OAuth devem permanecer no servidor.

## Webhooks

Consulte `client.webhooks.list_event_types()` para escolher os eventos, incluindo `document_approved`, `approval_rejected`, `signer_handoff` e `signer_replaced`. Configure `webhook_secret`, valide o corpo bruto antes de analisar o JSON e deduplique por `webhook-id` dentro da janela de assinatura.

```python
from assinafy import WebhookVerifier

verifier = WebhookVerifier(os.environ["ASSINAFY_WEBHOOK_SECRET"])
if not verifier.verify_delivery(raw_body, request_headers):
    raise ValueError("Assinatura de webhook inválida")
event = verifier.extract_event(raw_body)
```

## Respostas, erros e referência

Objetos e listas são devolvidos sem o envelope `{status, message, data}`. Listas paginadas têm `{"data": [...], "meta": {...}}`; downloads retornam `bytes`. O transporte envia cada requisição uma vez. Durante o processamento, `wait_until_ready()` consulta o documento novamente após erros transitórios e respeita `Retry-After` até o limite de tempo.

Use `client.tags.list({"expand": ["in_use", "documents_count"]})` para consultar o uso de etiquetas. Essas duas informações exigem acesso a todas as equipes. Envie nomes em `documents.append_tags()` e `documents.replace_tags()`. Um ID enviado ali vira uma etiqueta com esse texto. Para remover uma etiqueta com `documents.detach_tag()`, use o ID retornado por `documents.list_tags()`.

O upload e a criação a partir de um template sem equipe aceitam `team_id=""` para deixar o documento visível a todo o workspace. O proprietário também pode passar `None` ou `""` ao mover um documento ou envelope para fora de uma equipe.

Em `users.me()`, consulte `user.is_mfa_enabled` e a política `require_mfa` de cada workspace em `accounts`. Um proprietário com autenticação em dois fatores ativa pode exigi-la com `accounts.update({"require_mfa": True})`. A política se aplica ao painel e aos aplicativos da Assinafy. Use `accounts.upload_logo_details({"file_path": "logo.png"})` para obter `mime_type`, `version` e `updated_at` no envio da imagem.

Para receber avisos de falha na entrega de convites por e-mail, use `client.users.update_notification_preferences({"SignerEmailFailed": True})`. O proprietário controla o envio para o workspace com `client.accounts.update_notification_policy({"events": {"SignerEmailFailed": True}})`. Essa preferência não se aplica a push. Aplicativos OAuth de terceiros não podem alterar essas configurações.

Use `client.users.update_notification_preferences({"PlanLimitNear": True, "PlanLimitReached": True})` para receber os avisos mensais de consumo do plano gratuito. Esses avisos são pessoais e exclusivos de e-mail.

Se a API retornar `429 FreePlanEmailLimit`, aguarde o prazo de `retry_after` antes de enviar novos convites. Em caso de `429 FreePlanEmailLimitExceeded`, reduza o número de signatários em vez de repetir.

Capture `AssinafyError` e use `ApiError.status_code`, `code` (por exemplo `PlanRestricted`, `DocumentNotReady`, `DocumentClosed`), `errors` (erros por campo), `response_data`, `www_authenticate` (escopo OAuth ausente), `retry_after` e os campos `rate_limit_*` para erros HTTP e limites. `ValidationError` ocorre antes de I/O e `NetworkError` representa falhas de transporte.

Veja [todos os recursos e payloads](README.en.md#resource-reference), incluindo uso do workspace, políticas de notificação, preferências push, cópias certificadas e rotação de webhook com sobreposição de 24 horas. Cada método público documenta verbo, rota, corpo e resposta. Recursos disponíveis em `AssinafyClient`: `accounts`, `assignments`, `contracts`, `documents`, `embed`, `envelopes`, `fields`, `scheduled_sends`, `signer_documents`, `signers`, `tags`, `teams`, `templates`, `users`, `webhooks` e a fábrica `oauth()`.

## Desenvolvimento

```bash
ruff check src tests scripts
ruff format --check src tests scripts
mypy src scripts/live_smoke.py
pytest --cov=assinafy --cov-branch --cov-fail-under=90
```

Licença MIT. Consulte a [documentação oficial da API](https://api.assinafy.com.br/v1/docs) para scopes, limites, catálogos e schemas atuais.
