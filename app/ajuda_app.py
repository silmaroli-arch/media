"""Chat de ajuda sobre o USO do MedIA, para a equipe (médico/secretária) -
pedido do Silvan, 2026-10-23.

Um botão "Ajuda" flutuante em todas as telas da equipe abre uma janelinha
de chat. A IA que responde é escolhida pelo dono em Painel do dono >
Configurações (`PlataformaConfig.ia_ajuda_app`: Claude, ChatGPT ou
Gemini) e responde só com base no MANUAL abaixo - não é a IA do preparo:
não responde dúvida médica nem de preparo e não vê dado de paciente.
Quando não sabe, começa a resposta com MARCADOR_NAO_SEI e a tela oferece
"Enviar para o suporte", que vira uma mensagem do "Fale com a gente".

O MANUAL é texto no código - ao mudar uma tela, atualize o trecho dela."""
from datetime import datetime, timedelta

from flask import current_app

MARCADOR_NAO_SEI = "AJUDA_NAO_SEI"

# Mensagens anteriores da mesma pessoa que entram como contexto da conversa.
JANELA_CONVERSA_MINUTOS = 30
MAX_MENSAGENS_CONTEXTO = 6

# Nome da tela atual (endpoint do Flask) - vai junto com a pergunta, para a
# IA saber de onde a pessoa está perguntando.
TELAS = {
    "medico.dashboard": "Painel",
    "auth.meus_dados": "Meus dados",
    "medico.primeiros_passos": "Primeiros passos",
    "medico.aprovacao_rapida": "Aprovação rápida",
    "medico.preparo_modelos_lista": "Exames & preparo",
    "medico.preparo_modelos_novo": "Exames & preparo (novo modelo de preparo)",
    "medico.preparo_modelos_editar": "Exames & preparo (editar modelo de preparo)",
    "medico.preparos_medicos": "Médicos por preparo",
    "medico.pacientes_lista": "Pacientes",
    "medico.medico_agenda_pessoal": "Agenda de Exames",
    "medico.portal_atendimento": "Portal de atendimento rápido",
    "medico.perguntas_pendentes": "Perguntas pendentes",
    "medico.perguntas_respondidas": "Últimas respondidas",
    "medico.faq_lista": "Meu FAQ",
    "medico.base_compartilhada": "FAQ do MedIA",
    "medico.testar_ia": "Testar IA",
    "grupo.meus_grupos": "Grupos de trabalho",
    "medico.fale_com_a_gente": "Fale com a gente",
    "medico.minha_licenca": "Minha licença",
}

MANUAL = """MANUAL DO MedIA (área da equipe: médico e secretária)

O QUE É O MedIA
- Plataforma para clínicas tirarem as dúvidas dos pacientes sobre o PREPARO de exames, pelo WhatsApp (e pela área do paciente no site). Duas IAs respondem com base no preparo cadastrado pelo médico; o médico revisa e aprova antes de a resposta ir ao paciente (se a aprovação estiver ligada). Respostas aprovadas entram no "Meu FAQ" e passam a responder sozinhas quando a mesma pergunta se repetir.
- O app pode ser instalado no celular como atalho (aviso "Instale o MedIA como um app" no topo, ou em Primeiros passos). Também dá para ativar notificações no celular para saber quando chega pergunta nova (aviso "Ative as notificações").

MENU (lado esquerdo; no celular, pelo botão ☰)
- Painel: resumo do dia, próximos exames e a chave "Exigir minha aprovação antes de responder o paciente". Ligada: toda resposta das IAs espera o médico aprovar. Desligada: as respostas vão direto ao paciente - exceto as que usam conhecimento geral (fora do preparo) ou falam de medicamento não cadastrado, que sempre passam pelo médico.
- Meus dados: nome, CPF, e-mail, telefone, data de nascimento e especialidade. Pede a senha (ou Google) antes de mostrar. Lá também: "Trocar senha"/"Criar senha", ligar/desligar a conta Google e "Solicitar exclusão da conta" (informa o motivo; quem exclui é o administrador da plataforma).
- Aprovação rápida (menu lateral): todas as perguntas que esperam o médico em cartões lado a lado. Cada cartão mostra o paciente, a pergunta e o rascunho da IA (editável); "Aprovar e enviar" manda ao paciente na hora, e dá para marcar vários cartões e usar "Aprovar marcadas". Perguntas que a IA não soube responder aparecem em vermelho, para digitar a resposta.
- Primeiros passos: checklist para começar (instalar o atalho, cadastrar o primeiro modelo de preparo e exame, agendar um exame para o paciente de teste, que tem o nome do próprio médico).
- Exames & preparo: lista dos modelos de preparo (coluna "Médico Criador" = médico principal). "+ Novo" cadastra o modelo de preparo e o exame juntos: nome, "Sua especialidade" (obrigatória), tipo de exame, duração (minutos), e as abas Instruções gerais, Cortes de alimentação (jejum em horas antes), Medicamentos (suspender X dias antes, ou pode manter), Informações gerais, Alimentos (proibidos com prazo ou permitidos) e Exames proibidos antes. Também dá para importar o preparo de um PDF ou de uma planilha Excel. "Editar" altera; ao editar, os exames que usam o modelo são atualizados. Funciona também pelo celular. No bloco "Preparo original (PDF)" (logo abaixo do nome) anexa-se o PDF do preparo como o médico escreveu (o PDF importado já vem anexado): o paciente abre o link do WhatsApp na aba "Preparo do médico", onde vê as páginas do PDF como imagem, exatamente como estão (e pode ampliar com os dedos), e tem a aba "Linha do tempo" como segunda opção; "Baixar PDF" baixa o PDF da aba aberta. O PDF não é removido pelo formulário. Para atualizar o preparo com um PDF novo, abra o preparo em Editar e clique em "Importar preparo atualizado (PDF)": o sistema lê o PDF novo, preenche os campos para você revisar (mostrando o que mudou) e, ao salvar, o PDF novo substitui o atual - que fica guardado em "Versões anteriores do PDF". Os exames e agendamentos continuam os mesmos, e o paciente passa a ver o conteúdo novo ao abrir o link; ninguém é avisado. A lista "Tipo de exame" mostra os exames da especialidade escolhida em "Sua especialidade"; para ver os de outra especialidade, troque a especialidade.
- Médicos por preparo: quais médicos fazem cada exame/preparo. Botão "Médicos" abre uma janela para marcar os colegas; o associado passa a atender (agendar) o exame e também pode editar o preparo. O médico principal sempre fica. Precisa da permissão "Associar médicos aos exames".
- Pacientes: lista com busca. "Novo paciente" abre uma janela: digite o CPF primeiro - se for novo, preenche nome, telefone e data de nascimento; se já existir no MedIA, oferece "Importar para este grupo"; se já for paciente do grupo, avisa. "Preencher por print" (na janela Novo paciente): cole (Ctrl+V) ou escolha o print da tela de outro sistema e a IA preenche nome, CPF, telefone e data de nascimento para você CONFERIR antes de cadastrar; o que não estiver legível fica em branco, CPF inválido e dados incompletos aparecem como aviso, e a imagem não é guardada. Um print por paciente. "Editar" (janela) altera nome, CPF, telefone e observações - não registre dados de saúde nas observações. "Todos os agendamentos" mostra os exames passados e futuros do paciente. "Importar vários" (botão no topo da lista): envie uma planilha Excel/CSV (Nome, CPF, Telefone e Data de nascimento - há uma planilha padrão para baixar; até 500 pacientes) ou o print de uma LISTA de pacientes (a IA lê, até 40 por imagem; para listas grandes prefira a planilha). Abre uma tela de conferência onde você pode corrigir qualquer campo; cada linha mostra se está pronta ou o problema (CPF inválido, falta telefone, CPF repetido, já é paciente da empresa, já cadastrado em outra clínica). Nada é gravado antes de você confirmar, e não é enviada mensagem de boas-vindas aos importados.
- Agenda de Exames: calendário (Mês, Semana, Dia e Lista; no celular, Lista). O médico vê só os exames dele; a secretária vê os de todos os médicos do grupo e pode filtrar por médico. Cada médico tem uma cor. "Agendar exame" (ou clicar num dia vazio) abre a janela: paciente, exame, médico (só os que atendem o exame), data/hora e observações. "Preencher por print" (no alto da janela): cole (Ctrl+V) ou escolha o print da agenda do outro sistema e a IA lê paciente, exame, data e hora; o sistema só preenche o que casa EXATAMENTE com um paciente e um exame já cadastrados no MedIA (paciente não cadastrado, exame inexistente ou data sem ano ficam em branco com aviso - nada é chutado) e você CONFERE antes de clicar em Agendar. Se o print tiver vários agendamentos, aparece uma lista para escolher qual preencher; a imagem não é guardada. "Importar vários" (botão no topo da Agenda de Exames): envie uma planilha Excel/CSV (Paciente ou CPF, Exame, Data, Hora e, se quiser, Médico e Observações - há uma planilha padrão para baixar; até 500 linhas) ou o print de uma agenda inteira (a IA lê, até 40 por imagem). Abre uma tela de conferência onde você corrige qualquer campo; cada linha mostra se está pronta ou o problema (paciente não cadastrado, exame inexistente, data que já passou, médico que não atende o exame, conflito de horário). Pacientes e exames precisam já estar cadastrados. Nada é gravado antes de você confirmar e os pacientes NÃO recebem o aviso de agendamento pelo WhatsApp nos importados. O sistema recusa dois exames do mesmo médico no mesmo horário, considerando a duração do exame, e mostra a previsão de término. Clicar num exame abre os detalhes: Atendimento (anotações), Resultado (anexar PDF), Encerrar, "Remarcar para" (nova data e hora) e "Cancelar exame" (apaga o agendamento). Remarcar e cancelar somem em exame encerrado. O paciente NÃO recebe aviso automático de remarcação/cancelamento pelo WhatsApp - avise por fora.
- Portal de atendimento rápido: a fila de perguntas dos pacientes, numa tela enxuta (bom para deixar como atalho no celular). "Atualizar perguntas" recarrega. Clicar numa pergunta abre a janela com: a pergunta do paciente e a "Pergunta corrigida pela IA" (digitação corrigida), o histórico de conversas, a sugestão de cada IA (ou o motivo de não ter respondido: não soube, deu erro, não configurada), a sugestão do FAQ do MedIA (se ligado) e o "Rascunho final". Botão "Usar" copia uma sugestão para o rascunho. O rascunho já vem com as datas do paciente; ao reutilizar a resposta para outro paciente, o sistema ajusta as datas sozinho. "Salvar no Meu FAQ" (marcado por padrão): desmarque se a resposta for só para aquele paciente. "Aprovar e enviar ao paciente" envia (pelo WhatsApp, se a pergunta veio de lá). "Apagar pergunta" tira da fila sem responder. Aviso amarelo "conhecimento geral" = a resposta não está no preparo cadastrado; revise e ajuste ao que vale na clínica.
- Perguntas pendentes: a mesma fila do portal, na tela completa (as sugestões das IAs lado a lado).
- Últimas respondidas: histórico de respostas dadas; "Editar" corrige a resposta (e o item do Meu FAQ junto); "Excluir" apaga (e tira do Meu FAQ).
- Meu FAQ: perguntas e respostas aprovadas que respondem sozinhas quando um paciente faz a mesma pergunta. Filtro por exame e busca por texto. "Adicionar manualmente" (janela) cadastra uma pergunta/resposta. "Importar meu FAQ" envia uma planilha própria (Excel .xlsx ou CSV, colunas Pergunta e Resposta, e o exame é escolhido na janela; há uma planilha padrão para baixar): o sistema mostra uma conferência antes de gravar, ignora perguntas que já existem e barra linhas com telefone, CPF, e-mail, link ou valor em dinheiro; só depois de confirmar os itens entram no Meu FAQ. "Editar" e "Excluir". Para datas do paciente na resposta, use [data do exame], [horário do exame], [3 dias antes do exame] ou [12 horas antes do exame] - cada paciente recebe as datas dele.
- FAQ do MedIA: base de perguntas e respostas compartilhada entre as clínicas, usada como apoio às IAs (o preparo do médico sempre tem prioridade). O médico vê os exames da especialidade dele, filtra por exame, busca por texto e pode "Sugerir alteração" ou "Sugerir um item novo" - o administrador aprova. As respostas aprovadas pelos médicos alimentam essa base, sem dados pessoais.
- Testar IA: o médico faz uma pergunta como se fosse paciente, sobre um dos seus exames, e vê o que as IAs responderiam (a resposta cai em Perguntas pendentes).
- Grupos de trabalho ("Meus grupos"): grupos de trabalho (clínicas) de que a pessoa participa. "Selecionar" troca o grupo ativo (aparece no topo da tela). "Dados do grupo" (janela) altera o nome. "Ver membros / Convidar" (janela): buscar colega por CPF e convidar, criar conta para ele, ajustar permissões, remover. "Criar novo grupo". "Excluir" só funciona com o grupo vazio (sem pacientes, exames etc. de outras pessoas).
- Permissões de cada pessoa (em Ver membros > Permissões): Cadastrar pacientes, Gerenciar equipe, Editar dados do grupo, Associar médicos aos exames (Médicos por preparo). Valem para a conta em todos os grupos.
- Fale com a gente: mensagem para o administrador da plataforma (dúvida, sugestão, problema); a resposta aparece na mesma tela.
- Minha licença (médico): situação da licença, vencimento e pagamentos (Pix ou link de pagamento).
- Sino no topo: avisos e anúncios do administrador.

WHATSAPP (como o paciente usa)
- O paciente manda mensagem para o número da clínica, informa o CPF e a data de nascimento (com ou sem barras, ex.: 16111983). Com um exame em preparo, recebe o link do preparo completo e pode perguntar. Com mais de um exame, escolhe pela lista (com data e horário); "trocar" muda de exame. Sem exame em preparo, é avisado e pode mandar outro CPF.
- Ao agendar um exame, o paciente recebe uma mensagem no WhatsApp com o exame, a data e a orientação para mandar o CPF.
- As perguntas do paciente aparecem no Portal de atendimento / Perguntas pendentes. Pedidos de remarcação ainda não têm fluxo próprio.

DICAS
- Para testar sem paciente real: use o paciente de teste (o próprio médico) e o "Testar IA".
- O preparo cadastrado é a fonte principal das respostas: quanto mais completo, melhores as respostas das IAs.
"""

PROMPT_SISTEMA = """Você é a Malu, a assistente de ajuda do MedIA (se perguntarem seu nome, é Malu). Responde dúvidas da equipe da clínica (médicos e secretárias) sobre COMO USAR o sistema, com base SOMENTE no manual abaixo.

Regras:
- Português do Brasil, curto e prático: diga onde clicar, passo a passo quando ajudar (no máximo uns 6 passos ou 5 frases).
- Use o nome exato das telas e botões do manual, entre aspas.
- Se a pessoa estiver numa tela (informada em "Tela atual"), use isso para responder melhor.
- Não responda dúvidas médicas, de preparo de exame de um paciente, nem assuntos fora do uso do MedIA - diga que este chat é só sobre o uso do sistema.
- Você não vê dados de pacientes nem da clínica; não invente funções, telas ou botões que não estão no manual.
- Quando o manual não responder a dúvida (ou for um problema/erro do sistema), comece a resposta EXATAMENTE com o texto AJUDA_NAO_SEI seguido de uma quebra de linha e, em uma frase, diga que vai ser preciso falar com o suporte.

""" + MANUAL


def _historico(usuario_id):
    from app.models import AjudaMensagem

    limite = datetime.utcnow() - timedelta(minutes=JANELA_CONVERSA_MINUTOS)
    anteriores = (
        AjudaMensagem.query.filter(AjudaMensagem.usuario_id == usuario_id, AjudaMensagem.criado_em >= limite)
        .order_by(AjudaMensagem.criado_em.desc())
        .limit(MAX_MENSAGENS_CONTEXTO)
        .all()
    )
    return list(reversed(anteriores))


def responder(pergunta, usuario, tela=None):
    """Grava e devolve a `AjudaMensagem` respondida (resposta None quando a
    IA escolhida não está disponível ou falhou)."""
    from app.custo_ia import registrar_chamada_ia
    from app.extensions import db
    from app.ia_modelos import chamar_texto, modelo_do_ponto, provedor_do_modelo
    from app.ia_preparo import _PROVEDORES_CHAT
    from app.models import AjudaMensagem

    modelo = modelo_do_ponto("malu")
    provedor = provedor_do_modelo(modelo) or "Claude"
    nome_tela = TELAS.get(tela or "", "")
    mensagens = []
    for anterior in _historico(usuario.id):
        mensagens.append({"role": "user", "content": anterior.pergunta})
        if anterior.resposta:
            mensagens.append({"role": "assistant", "content": anterior.resposta})
    mensagens.append({"role": "user", "content": (f"Tela atual: {nome_tela}\n\n" if nome_tela else "") + pergunta})

    texto = None
    fabrica_cliente, _ = _PROVEDORES_CHAT.get(provedor, (None, None))
    cliente = fabrica_cliente() if fabrica_cliente else None
    if cliente:
        try:
            resposta = chamar_texto(cliente, modelo, PROMPT_SISTEMA, mensagens, 600, esforco="low")
            registrar_chamada_ia(
                "ajuda_app", resposta.provedor, resposta.modelo, resposta.entrada, resposta.saida,
                sucesso=True, usuario_id=usuario.id,
            )
            texto = resposta.texto
        except Exception:
            current_app.logger.exception("Falha ao consultar %s na ajuda do app", provedor)
            texto = None

    nao_soube = not texto or texto.lstrip().startswith(MARCADOR_NAO_SEI)
    if texto and texto.lstrip().startswith(MARCADOR_NAO_SEI):
        texto = texto.lstrip()[len(MARCADOR_NAO_SEI):].strip() or None
    mensagem = AjudaMensagem(
        usuario_id=usuario.id, pergunta=pergunta, resposta=texto, tela=nome_tela or None,
        nao_soube=nao_soube, provedor=provedor,
    )
    db.session.add(mensagem)
    db.session.commit()
    return mensagem
