import io
import json
import os
import re
import secrets
import uuid
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (
    Blueprint, render_template, redirect, url_for, request, flash, session,
    current_app, jsonify, Response, stream_with_context, abort, send_file,
)
from markupsafe import Markup
from werkzeug.utils import secure_filename
from flask_login import login_required, current_user, logout_user
from sqlalchemy import or_, and_, func

from app.fuso import agora_brasilia, utc_para_brasilia
from app.extensions import db
from app.models import (
    AjudaMensagem, Paciente, Usuario, Exame, Agendamento, FaqItem,
    PerguntaPendente, GrupoPaciente, Grupo, GrupoMembro, GrupoConvite,
    PreparoModelo, PreparoCorte, PreparoMedicamentoSuspenso, PreparoInfoGeral, PreparoAlimento,
    PreparoExameAnterior, PreparoMedicamentoMantido, Medicamento, normalizar_telefone,
    ChatMensagem, ResultadoExame, PushSubscription, LicencaPagamento, garantir_meses_licenca,
    PlataformaConfig, MensagemSuporte, Notificacao, TipoExame, BaseConhecimentoItem, BaseConhecimentoSugestao,
    ConversaWhatsapp,
    tipos_exame_ordenados, TipoExameSugestao,
    encontrar_conta_paciente, encontrar_conta_paciente_por_cpf, formatar_nome_proprio,
    telefone_incompleto, validar_cpf,
)
from app.especialidades import ESPECIALIDADES, especialidade_valida
from app.mercadopago_integration import (
    criar_preferencia_pagamento, criar_preferencia_pagamento_anual, criar_cobranca_pix,
    MercadoPagoNaoConfigurado, descrever_erro,
)
from app.clinica_utils import (
    clinica_atual, clinicas_do_usuario, selecionar_clinica,
    empresa_atual, empresas_do_usuario, selecionar_empresa,
    filiais_atuais, filtro_escopo_atual,
    tem_algum_vinculo_de_grupo, proximo_seguro,
)
from app.pdf_preparo import extrair_sugestao_de_pdf, extrair_sugestao_de_texto
from app.ia_pdf_preparo import extrair_sugestao_de_pdf_com_ia_stream
from app.ia_preparo import responder_com_ia, formatar_situacao_ias
from app.faq_engine import buscar_resposta
from app.marcadores_resposta import de_leitura, generalizar_datas, para_leitura, resposta_para_paciente
from app.custo_ia import registrar_chamada_ia
from app.whatsapp_envio import (
    enviar_boas_vindas_whatsapp, enviar_preparo_cadastrado_whatsapp,
    enviar_agendamento_criado_whatsapp,
)
from app.xlsx_preparo import extrair_sugestoes_de_xlsx
from app.cripto_fiscal import criptografar_bytes, criptografar_texto
from app.nfse import dados_faltando_tomador
from app.preparo_pdf_paginas import garantir_paginas, gerar_paginas
from app.preparo_pdf_original import (
    aplicar_no_modelo as aplicar_pdf_original, guardar_pendente as guardar_pdf_pendente, pendente_da_sessao,
    resposta_imagem_pagina, resposta_pdf_original,
)
from cryptography.hazmat.primitives.serialization import pkcs12

medico_bp = Blueprint("medico", __name__, url_prefix="/equipe")

# Pasta onde os PDFs de resultado de exame são salvos — ver `resultado_upload`.
# Aviso: em produção (Elastic Beanstalk) o disco da instância não é
# persistente entre deploys/reinícios; para um uso mais robusto no futuro,
# trocar por um armazenamento externo (ex.: S3).
PASTA_RESULTADOS = "resultados_exame"

def _parse_data_nascimento(valor_str):
    """Converte a data de nascimento digitada para um date, aceitando o
    formato brasileiro (DD/MM/AAAA, usado pelo campo com máscara no
    formulário) e, por compatibilidade, o formato ISO (AAAA-MM-DD, usado
    antes quando o campo era um <input type="date"> nativo)."""
    valor_str = (valor_str or "").strip()
    if not valor_str:
        return None
    for formato in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(valor_str, formato).date()
        except ValueError:
            continue
    return None


def _pessoa_da_empresa(usuario_id, empresa):
    """O usuário faz parte deste Grupo (tenant)? Fatia 5: checagem direta
    via GrupoMembro ativo - substitui o antigo vínculo por filial
    (ClinicaMembro) ou por ser quem fundou a Empresa (empresa_fundadora_id),
    já que agora o dono do Grupo já nasce com um GrupoMembro (ver
    Grupo.novo() em routes_grupo.py) - não existe mais o caso "fundador sem
    vínculo nenhum ainda"."""
    return GrupoMembro.query.filter_by(grupo_id=empresa.id, usuario_id=usuario_id, ativo=True).first() is not None


def _filiais_da_empresa():
    """Fatia 5: TODAS as "filiais" da empresa atual - como não existe mais
    o conceito de várias filiais dentro do mesmo tenant, isso é sempre uma
    lista de 0 ou 1 elemento (o próprio Grupo atual). Mantida pelo nome só
    por compatibilidade com o restante do arquivo."""
    return filiais_atuais()


def _filiais_da_empresa_ids():
    return [f.id for f in _filiais_da_empresa()]


def _grupos_da_empresa_ids():
    """Fatia 5: o Grupo atual JÁ é o grupo - não precisa mais de
    .grupo_pareado() (só necessário enquanto Clinica era a unidade real)."""
    return _filiais_da_empresa_ids()


def _filtro_pacientes_da_empresa():
    """Filtro SQLAlchemy para "pacientes do escopo atual". Fatia 5: o
    paciente é uma identidade global (ver Paciente em app/models.py) e,
    havendo Grupo, a associação canônica é 100% por GrupoPaciente.

    Fatia 6: quando a conta é solo (sem Grupo nenhum ainda), não existe
    GrupoPaciente pra criar - o paciente fica associado diretamente ao
    dono pessoal (`Paciente.cadastrado_por_id`), mesmo padrão dos outros
    modelos (ver clinica_utils.filtro_escopo_atual()).

    Pedido do Silvan (2026-09-10, revisão desta mesma data): o Paciente
    criado automaticamente no cadastro do médico (ver
    routes_medico._paciente_teste_do_medico) deixou de ser excluído daqui
    - antes ("Paciente de teste", Paciente.eh_teste=True) ele nunca
    aparecia em nenhuma lista/contagem/relatório; agora é um paciente REAL
    como outro qualquer, incluído normalmente neste filtro, para que o
    médico possa aprender o sistema (agenda, atendimento) na própria
    pele. O campo Paciente.eh_teste continua existindo no banco só por
    compatibilidade com o dado histórico - nada mais o define como True."""
    grupo_ids = _grupos_da_empresa_ids()
    if not grupo_ids:
        return Paciente.cadastrado_por_id == current_user.id
    paciente_ids_do_grupo = db.session.query(GrupoPaciente.paciente_id).filter(
        GrupoPaciente.grupo_id.in_(grupo_ids)
    )
    return Paciente.id.in_(paciente_ids_do_grupo)


def _associar_paciente_ao_escopo_atual(paciente, empresa):
    """Torna este paciente visível no escopo atual: cria o GrupoPaciente
    que faltar quando há um Grupo (tenant) atual - equivalente ao antigo
    "paciente é da empresa" (Paciente.empresa_id), agora feito via
    associação em vez de campo direto na tabela (ver
    _filtro_pacientes_da_empresa acima).

    Fatia 6: quando a conta é solo (`empresa` é None), não há Grupo pra
    associar - o paciente passa a ter este usuário como dono pessoal
    (`cadastrado_por_id`), sem precisar de GrupoPaciente nenhum."""
    if not empresa:
        if paciente.cadastrado_por_id == current_user.id:
            return 0
        paciente.cadastrado_por_id = current_user.id
        return 1
    if GrupoPaciente.query.filter_by(grupo_id=empresa.id, paciente_id=paciente.id).first():
        return 0
    db.session.add(GrupoPaciente(grupo_id=empresa.id, paciente_id=paciente.id))
    return 1


def _gerar_codigo_cadastro_paciente():
    """Gera um código curto e único para o link público de auto-cadastro
    de paciente (ver auth.cadastro_paciente). Fatia 5: o código agora vive
    no Grupo (Grupo.codigo_cadastro_paciente, mesma coluna que Empresa/
    Clinica já tinham)."""
    for _ in range(10):
        codigo = secrets.token_urlsafe(6).replace("_", "").replace("-", "")[:8]
        if not Grupo.query.filter_by(codigo_cadastro_paciente=codigo).first():
            return codigo
    # Praticamente impossível de cair aqui (espaço de códigos é enorme),
    # mas por segurança nunca deixa a função sem devolver um código.
    return secrets.token_hex(8)


def staff_required(f):
    """Garante que o usuário é da equipe (médico/secretária). Como quase
    todo mundo só tem vínculo em um Grupo (ou nenhum ainda - ver abaixo),
    ele é escolhido automaticamente; só quem atua em Grupos diferentes cai
    na tela de escolha.

    Fatia 6: não ter NENHUM Grupo deixou de ser um erro - é o estado normal
    de uma conta solo, que ainda nunca convidou ninguém (ver
    routes_auth.py:cadastro(), que parou de criar um Grupo automaticamente).
    Os dados dessa conta ficam escopados pelo dono pessoal em vez de por
    Grupo (ver clinica_utils.filtro_escopo_atual()) - a rota segue
    normalmente, só `empresa_atual()` retorna None. Isso é diferente de ter
    um Grupo BLOQUEADO pelo dono da plataforma - esse caso continua sendo
    barrado, como sempre foi (`tem_algum_vinculo_de_grupo()` distingue os
    dois: "nunca teve Grupo" de "tem Grupo, mas bloqueado")."""
    @wraps(f)
    def decorado(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_staff:
            flash("Acesso restrito à equipe médica/secretaria.", "danger")
            return redirect(url_for("auth.login"))

        # Restruturação de 2026-09-02: sem job agendado, a checagem de
        # trial/inadimplência do médico roda aqui, a cada acesso autenticado
        # de uma tela da equipe - não só na tela "Minha licença" (ver
        # Usuario.verificar_vencimento_licenca).
        if current_user.tipo == "medico":
            novos_meses = garantir_meses_licenca(current_user)
            mudou_status = current_user.verificar_vencimento_licenca()
            if mudou_status or novos_meses:
                db.session.commit()

        if empresa_atual() is None:
            if clinicas_do_usuario():
                # Ambíguo: 2+ Grupos ativos e nenhum selecionado ainda.
                # Propaga a URL que a pessoa estava tentando acessar (ex.:
                # /equipe/portal, ver medico.portal_atendimento) - sem
                # isso, quem tem vínculo em mais de um Grupo sempre caía
                # no painel principal depois de escolher a empresa, mesmo
                # tendo entrado por um atalho direto pra uma tela
                # específica (ver medico.escolher_clinica, que lê esse
                # parâmetro de volta).
                return redirect(url_for("medico.escolher_clinica", next=request.path))
            if tem_algum_vinculo_de_grupo():
                # Tem Grupo(s), mas todos bloqueados - continua barrado.
                logout_user()
                flash(
                    "Sua conta não está vinculada a nenhuma clínica ativa. "
                    "Fale com o administrador da sua clínica ou com o suporte.",
                    "danger",
                )
                return redirect(url_for("auth.login"))
            # Nenhum Grupo NUNCA existiu para esta conta - modo solo,
            # segue normalmente com escopo pessoal.

        return f(*args, **kwargs)
    return decorado


def permissao_required(campo):
    """Algumas ações administrativas (cadastrar paciente novo, gerenciar a
    equipe, filiais e dados da clínica) exigem uma permissão específica.
    Como nem toda clínica tem uma secretária, essa permissão não é fixa
    por papel ('secretaria' vs. 'medico') — cada pessoa da equipe tem um
    conjunto próprio de permissões, definido em Usuario.perm_*."""
    def decorator(f):
        @wraps(f)
        def decorado(*args, **kwargs):
            if not getattr(current_user, campo, False):
                flash(
                    "Você não tem permissão para acessar essa área. Fale com "
                    "quem administra sua clínica.",
                    "danger",
                )
                return redirect(url_for("medico.dashboard"))
            return f(*args, **kwargs)
        return decorado
    return decorator


def eh_medico():
    return current_user.is_authenticated and current_user.tipo == "medico"


def _restringir_perguntas_para_medico(query):
    """Restringe uma query de PerguntaPendente às perguntas que ESTE médico
    logado pode ver: as de exames dos quais ele é responsável (principal ou
    "extra" - ver Exame.medico_pode_atender), mais as perguntas GERAIS (sem
    exame associado) quando ele também tiver perm_pacientes - caso do médico
    fundador de uma clínica sem secretária, que acumula o papel de quem
    administra pacientes. Vale pra QUALQUER médico, mesmo com perm_pacientes:
    ter permissão administrativa não deve fazer um médico ver perguntas de
    exames de OUTRO médico da mesma clínica - só a secretária/dono, que não
    são "donos" de exame nenhum, veem tudo."""
    condicoes = [Exame.medico_id == current_user.id, Exame.medicos_extra.any(id=current_user.id)]
    if current_user.perm_pacientes:
        condicoes.append(PerguntaPendente.exame_id.is_(None))
    return query.outerjoin(Exame, PerguntaPendente.exame_id == Exame.id).filter(or_(*condicoes))


def medicos_da_clinica(clinica):
    """Lista os médicos (usuários) vinculados e ativos nesta clínica."""
    return [m for m in clinica.medicos_e_secretarias if m.tipo == "medico"]


def medicos_das_filiais(filiais):
    """Médicos distintos vinculados a qualquer uma das filiais informadas —
    uma pessoa que atende em duas filiais da empresa aparece uma única vez."""
    vistos = {}
    for f in filiais:
        for m in f.medicos_e_secretarias:
            if m.tipo == "medico":
                vistos.setdefault(m.id, m)
    return sorted(vistos.values(), key=lambda m: (m.nome or "").lower())


def _medicos_do_escopo_atual(grupo):
    """Fatia 6: médicos disponíveis no escopo atual - os da clínica/Grupo,
    se houver um; senão (conta solo, sem Grupo) só o próprio usuário
    logado, se ele for médico - não existe "equipe" pra listar sem Grupo,
    então uma secretária sozinha (sem médico algum) não tem ninguém pra
    escolher aqui."""
    if grupo:
        return medicos_da_clinica(grupo)
    return [current_user] if eh_medico() else []


def _filtro_exame_por_filial(filial):
    """Fatia 6: filtro SQLAlchemy pra "exames desta filial/Grupo" usado em
    medico.agenda_novo - quando não há Grupo (conta solo, `filial` é
    None), o escopo passa a ser o dono pessoal (criado_por_id), mesmo
    padrão de clinica_utils.filtro_escopo_atual()."""
    if filial:
        return Exame.grupo_id == filial.id
    return and_(Exame.grupo_id.is_(None), Exame.criado_por_id == current_user.id)


def _filial_do_form(filiais, campo="clinica_id"):
    """Filial escolhida num formulário de cadastro, sempre validada contra
    as filiais acessíveis do usuário (fronteira de acesso). Quando a pessoa
    só atua numa filial, o campo nem aparece na tela e essa única filial é
    usada direto — mesmo comportamento de antes."""
    if len(filiais) == 1:
        return filiais[0]
    filial_id = request.form.get(campo, type=int)
    return next((f for f in filiais if f.id == filial_id), None)


# ---------- Seleção de empresa (tenant) ----------

@medico_bp.route("/clinica", methods=["GET", "POST"])
@login_required
def escolher_clinica():
    """Escolha da EMPRESA em que a pessoa vai trabalhar agora. Não existe
    mais troca de filial: dentro da empresa, os dados de todas as filiais em
    que a pessoa atua aparecem juntos, com a filial indicada em cada
    registro. Esta tela só aparece no caso raro de a pessoa ter vínculo em
    mais de uma empresa (tenants diferentes); com uma só, é automático.

    O nome da rota (e a URL) foi mantido para não quebrar links antigos.

    Propaga "next" (ver app.clinica_utils.proximo_seguro e
    routes_auth.py:login) - quem chegou aqui via staff_required por ter
    vínculo em mais de um Grupo (ex.: tentando abrir um atalho direto pra
    /equipe/portal) volta pro destino original depois de escolher a
    empresa, em vez de sempre cair no painel principal."""
    if not current_user.is_staff:
        return redirect(url_for("index"))

    destino = proximo_seguro(request.values.get("next"))

    clinicas = clinicas_do_usuario()

    if not clinicas:
        logout_user()
        flash(
            "Sua conta não está vinculada a nenhuma clínica ativa. "
            "Fale com o administrador da sua clínica ou com o suporte.",
            "danger",
        )
        return redirect(url_for("auth.login"))

    empresas = empresas_do_usuario()

    if request.method == "POST":
        empresa_id = request.form.get("empresa_id", type=int)
        if empresa_id and selecionar_empresa(empresa_id):
            return redirect(destino or url_for("medico.dashboard"))
        # Compatibilidade com links/formulários antigos que mandavam uma
        # filial: passa a valer só como filial padrão de formulário (e
        # define a empresa dela) — não filtra mais nada.
        clinica_id = request.form.get("clinica_id", type=int)
        if clinica_id and selecionar_clinica(clinica_id):
            return redirect(destino or url_for("medico.dashboard"))
        flash("Empresa inválida.", "danger")

    if len(empresas) == 1:
        selecionar_empresa(empresas[0].id)
        return redirect(destino or url_for("medico.dashboard"))

    return render_template("medico/escolher_clinica.html", empresas=empresas, proximo=destino)


@medico_bp.route("/primeiros-passos")
@login_required
@staff_required
def primeiros_passos():
    """"Primeiros passos" - checklist opcional, acessível a qualquer
    momento pelo menu lateral (não é mais forçado logo após o cadastro,
    ver auth.cadastro): atalho na tela de início (médico e secretária) e,
    só para médico(a), modelo de preparo (que já cria o exame gêmeo junto -
    ver preparo_modelos_novo) - cada item mostra se já foi feito (com base
    no que a pessoa já tem cadastrado) e permite pular pra qualquer outro a
    qualquer momento (ver medico.atalhos / preparo_modelos_novo, que aceita
    o parâmetro "wizard=1")."""
    # Restruturação de 2026-09 (pedido do Silvan): "modelo de preparo" e
    # "exame" viraram uma coisa só (ver preparo_modelos_novo) - o checklist
    # passa a ter um item só cobrindo os dois.
    tem_preparo = False
    if eh_medico():
        tem_preparo = PreparoModelo.query.filter(
            filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id)
        ).first() is not None
    # Próximo passo depois do preparo (pedido do Silvan, 2026-10-01): criar um
    # agendamento para o paciente de teste. Feito = o médico já tem algum
    # agendamento próprio no escopo atual.
    tem_agendamento = False
    if eh_medico():
        tem_agendamento = Agendamento.query.filter(
            filtro_escopo_atual(Agendamento.grupo_id, Agendamento.criado_por_id),
            Agendamento.medico_id == current_user.id,
        ).first() is not None
    return render_template(
        "medico/primeiros_passos.html", tem_preparo=tem_preparo, tem_agendamento=tem_agendamento,
    )


@medico_bp.route("/primeiros-passos/atalhos", methods=["GET", "POST"])
@login_required
@staff_required
def atalhos():
    """Item "Atalho na tela de início" do checklist "Primeiros passos"
    (ver primeiros_passos() acima): tela única mostrando como adicionar o
    atalho (iOS: passo a passo manual; Android: botão real via
    beforeinstallprompt), igual pra médico(a) ou secretário(a). Acessível
    quantas vezes quiser pelo menu - sem gate de localStorage nem estado
    de "já visto" (diferente do aviso "de sempre" em base.html)."""
    if request.method == "POST":
        if current_user.tipo == "medico":
            return redirect(url_for("medico.preparo_modelos_novo", wizard=1))
        return redirect(url_for("medico.primeiros_passos"))

    return render_template("medico/atalhos.html")


@medico_bp.route("/")
@login_required
@staff_required
def dashboard():
    filiais = filiais_atuais()

    agendamentos_q = Agendamento.query.filter(filtro_escopo_atual(Agendamento.grupo_id, Agendamento.criado_por_id))
    # Médico logado com o próprio login vê no painel APENAS a agenda DELE -
    # independente das permissões administrativas que tenha (um médico
    # fundador com todas as permissões continua vendo as telas
    # administrativas, mas a agenda do painel é a dele, não a da clínica
    # inteira). Secretária/configurador continuam vendo a agenda de todos.
    if eh_medico():
        agendamentos_q = agendamentos_q.filter(Agendamento.medico_id == current_user.id)
    # "Pendente de resposta" no painel conta as duas situações que
    # aparecem na tela "Perguntas dos pacientes" (ver
    # medico.perguntas_pendentes) esperando alguma ação do médico: as que
    # ainda não têm nenhum rascunho (status "pendente") E as que a IA já
    # rascunhou mas ainda aguardam aprovação (status "aguardando_aprovacao")
    # — antes só a primeira era contada aqui, então uma pergunta com
    # rascunho da IA aparecia como card zerado mesmo tendo o que revisar.
    pendentes_q = PerguntaPendente.query.filter(
        filtro_escopo_atual(PerguntaPendente.grupo_id, PerguntaPendente.criado_por_id),
        PerguntaPendente.status == "pendente",
    )
    aguardando_q = PerguntaPendente.query.filter(
        filtro_escopo_atual(PerguntaPendente.grupo_id, PerguntaPendente.criado_por_id),
        PerguntaPendente.status == "aguardando_aprovacao",
    )
    if eh_medico() and not current_user.perm_pacientes:
        total_pacientes = (
            db.session.query(Agendamento.paciente_id)
            .filter(
                filtro_escopo_atual(Agendamento.grupo_id, Agendamento.criado_por_id),
                Agendamento.medico_id == current_user.id,
            )
            .distinct()
            .count()
        )
    else:
        total_pacientes = Paciente.query.filter(_filtro_pacientes_da_empresa()).count()

    # Perguntas pendentes: um médico só vê (e conta) as de exames dos quais é
    # responsável, mais as gerais quando também administra pacientes - vale
    # mesmo pra médico com perm_pacientes (ver _restringir_perguntas_para_medico).
    if eh_medico():
        pendentes_q = _restringir_perguntas_para_medico(pendentes_q)
        aguardando_q = _restringir_perguntas_para_medico(aguardando_q)

    # Link de auto-cadastro de paciente é da EMPRESA e fica aqui no
    # Painel - gera o código na primeira vez que o painel é aberto. Fatia
    # 6: conta solo (sem Grupo ainda) não tem onde pendurar esse código -
    # o link de auto-cadastro público só existe depois que a pessoa forma
    # um Grupo de verdade.
    empresa = empresa_atual()
    if empresa and not empresa.codigo_cadastro_paciente:
        empresa.codigo_cadastro_paciente = _gerar_codigo_cadastro_paciente()
        db.session.commit()

    # Fatia 5: convites de Grupo (GrupoConvite, por CPF - ver
    # routes_grupo.py:convidar/responder_convite) pendentes para este
    # usuário - substitui o antigo convite por código mestre
    # (ConviteVinculo), que era só para médico; GrupoConvite vale para
    # qualquer papel de equipe.
    convites_pendentes = (
        GrupoConvite.query.filter_by(usuario_convidado_id=current_user.id, status="pendente")
        .order_by(GrupoConvite.criado_em.asc())
        .all()
    )

    proximos = (
        agendamentos_q.filter(Agendamento.data_hora >= datetime.utcnow())
        .order_by(Agendamento.data_hora.asc())
        .limit(5)
        .all()
    )
    pendentes = pendentes_q.count() + aguardando_q.count()

    # Pedido do Silvan (2026-09-13/14, movido pro painel em 2026-09-25 -
    # antes só ficava no Portal de atendimento rápido): liga/desliga a
    # exigência de aprovação antes de uma resposta de alimento/
    # medicamento/IA ir pro paciente (ver medico.perguntas_configuracao).
    grupo_atual_aprovacao = empresa_atual()
    aprovacao_ativa = (
        grupo_atual_aprovacao.aprovacao_perguntas_paciente if grupo_atual_aprovacao
        else current_user.aprovacao_perguntas_paciente
    )
    confiar_ia = bool(
        grupo_atual_aprovacao.confiar_ia_fora_do_preparo if grupo_atual_aprovacao
        else current_user.confiar_ia_fora_do_preparo
    )

    # Restruturação de 2026-09-02 (pedido do Silvan): o painel do médico
    # passa a mostrar o status da própria licença (trial/Ativo/Bloqueado) -
    # a checagem de vencimento já rodou em staff_required, então aqui é só
    # exibição (ver _LICENCA_LABELS, reaproveitado de medico.minha_licenca).
    licenca_label = licenca_cor = licenca_vencimento = None
    if eh_medico():
        licenca_label, licenca_cor = _LICENCA_LABELS.get(
            current_user.licenca_status, (current_user.licenca_status, "secondary")
        )
        # Só faz sentido mostrar essa data no painel enquanto for o prazo do
        # trial (ver dashboard.html) - depois que vira "ativa",
        # licenca_vencimento fica sendo só a data (passada) em que o trial
        # acabou, não uma próxima cobrança (isso é por mês, em
        # LicencaPagamento) - mostrar ali confundiria, parecendo atraso.
        licenca_vencimento = current_user.licenca_vencimento

    return render_template(
        "medico/dashboard.html",
        clinica=clinica_atual(),
        empresa=empresa,
        filiais=filiais,
        total_pacientes=total_pacientes,
        proximos=proximos,
        pendentes=pendentes,
        convites_pendentes=convites_pendentes,
        aprovacao_ativa=aprovacao_ativa, confiar_ia=confiar_ia,
        licenca_label=licenca_label,
        licenca_cor=licenca_cor,
        licenca_vencimento=licenca_vencimento,
    )


# ---------- Pacientes ----------

@medico_bp.route("/pacientes")
@login_required
@staff_required
def pacientes_lista():
    if eh_medico() and not current_user.perm_pacientes:
        # Médico sem a permissão administrativa de pacientes: só vê quem já
        # tem algum agendamento com ele mesmo — "acompanhar somente os seus
        # pacientes". Quem tem essa permissão (ex.: o médico fundador da
        # empresa, que também pode cadastrar pacientes novos) precisa ver
        # todos os pacientes da clínica, senão nem o paciente que ele mesmo
        # acabou de cadastrar apareceria na lista antes do 1º agendamento.
        pacientes = (
            Paciente.query.join(Agendamento, Agendamento.paciente_id == Paciente.id)
            .filter(_filtro_pacientes_da_empresa(), Agendamento.medico_id == current_user.id)
            .distinct()
            .order_by(Paciente.nome)
            .all()
        )
    else:
        pacientes = Paciente.query.filter(_filtro_pacientes_da_empresa()).order_by(Paciente.nome).all()

    # Pedido do Silvan (2026-09-10, revisão desta mesma data): o paciente
    # criado automaticamente no cadastro do médico (ver
    # _paciente_teste_do_medico) deixou de ser um cadastro "de teste"
    # escondido à parte - agora é um Paciente real, incluído normalmente
    # em `pacientes` acima (via _filtro_pacientes_da_empresa), sem
    # tratamento especial nesta tela.
    # Janela "Novo paciente" (pedido do Silvan, 2026-10-21): depois de um
    # erro no cadastro, a lista volta com a janela aberta e os campos
    # preenchidos (ver _voltar_com_erro em pacientes_novo).
    novo_form = session.pop("novo_paciente_form", None) if request.args.get("novo") else None
    editar_form = session.pop("editar_paciente_form", None)
    return render_template(
        "medico/pacientes_lista.html", pacientes=pacientes, novo_form=novo_form, editar_form=editar_form,
    )


@medico_bp.route("/pacientes/buscar-cpf")
@login_required
@staff_required
@permissao_required("perm_pacientes")
def pacientes_buscar_cpf():
    """1º passo da janela "Novo paciente": o CPF já é paciente deste grupo,
    tem cadastro na plataforma (outra clínica ou autocadastro, e aí é só
    importar) ou é novo? Devolve JSON."""
    cpf = request.args.get("cpf", "").strip()
    if not validar_cpf(cpf):
        return {"situacao": "invalido"}
    encontrado = _buscar_paciente_por_cpf_plataforma(cpf)
    if not encontrado:
        return {"situacao": "novo"}
    if Paciente.query.filter(_filtro_pacientes_da_empresa(), Paciente.id == encontrado.id).first():
        return {"situacao": "ja_e_paciente", "nome": encontrado.nome}
    return {"situacao": "importar", "nome": encontrado.nome}


@medico_bp.route("/pacientes/solicitacoes")
@login_required
@staff_required
def pacientes_solicitacoes():
    """Cadastros de paciente feitos pelo próprio app (ver
    auth.cadastro_paciente), ainda aguardando a equipe aceitar. Qualquer
    membro da equipe pode ver e decidir — não é restrito por perm_pacientes,
    já que aceitar/recusar um cadastro não é a mesma coisa que gerenciar o
    cadastro completo do paciente."""
    pendentes = (
        Paciente.query.filter(_filtro_pacientes_da_empresa(), Paciente.status_cadastro == "pendente")
        .order_by(Paciente.criado_em.asc())
        .all()
    )
    return render_template("medico/pacientes_solicitacoes.html", pendentes=pendentes)


@medico_bp.route("/pacientes/<int:paciente_id>/cadastro/decidir", methods=["POST"])
@login_required
@staff_required
def pacientes_cadastro_decidir(paciente_id):
    """Aceita ou rejeita o cadastro de um paciente. Usada tanto na fila de
    solicitações pendentes (medico.pacientes_solicitacoes) quanto na tela
    de detalhe do paciente (medico.pacientes_detalhe) - essa segunda
    permite reverter uma decisão a qualquer momento (ex.: rejeitou por
    engano, ou o paciente resolveu a pendência e agora pode ser aprovado),
    por isso não exige mais que o status atual seja "pendente"."""
    paciente = Paciente.query.filter(
        Paciente.id == paciente_id, _filtro_pacientes_da_empresa()
    ).first_or_404()
    acao = request.form.get("acao")
    if acao == "aceitar":
        paciente.status_cadastro = "aprovado"
        db.session.commit()
        flash(f"Cadastro de {paciente.nome} aceito — já pode solicitar agendamento.", "success")
    elif acao == "rejeitar":
        paciente.status_cadastro = "rejeitado"
        db.session.commit()
        flash(f"Cadastro de {paciente.nome} rejeitado.", "success")
    else:
        flash("Ação inválida.", "danger")

    # Vem da tela de detalhe do paciente -> volta pra lá; vem da fila de
    # solicitações pendentes -> continua lá (fluxo de processar vários).
    if request.form.get("origem") == "detalhe":
        return redirect(url_for("medico.pacientes_detalhe", paciente_id=paciente.id))
    return redirect(url_for("medico.pacientes_solicitacoes"))


def _buscar_paciente_por_cpf_plataforma(cpf):
    """Acha o cadastro mais recente de um paciente na PLATAFORMA inteira
    pelo CPF (comparado só nos dígitos - o CPF é guardado como digitado).
    É a base do fluxo "importar paciente": o paciente se cadastra uma vez,
    independente de clínica (ver auth.cadastro_paciente_global), e cada
    clínica o importa pelo CPF na recepção."""
    digitos = re.sub(r"\D", "", cpf or "")
    if len(digitos) < 11:
        return None
    expr = func.replace(func.replace(func.replace(Paciente.cpf, ".", ""), "-", ""), " ", "")
    return (
        Paciente.query.filter(expr == digitos)
        .order_by(Paciente.id.desc())
        .first()
    )


# ---------- Importar vários pacientes (planilha ou print de lista) ----------

MAX_PACIENTES_PRINT = 40


def _validar_linhas_pacientes(linhas):
    """Confere cada linha ({nome, cpf, telefone, data_nascimento}) com as MESMAS
    regras do cadastro individual e devolve a lista com os campos já formatados
    e `problema` (texto, ou None se pode ser importada). Regra fixa, sem IA."""
    do_escopo = {i for (i,) in db.session.query(Paciente.id).filter(_filtro_pacientes_da_empresa()).all()}
    cpf_para_id = {}
    for pid, cpf in db.session.query(Paciente.id, Paciente.cpf).filter(Paciente.cpf.isnot(None)).all():
        cpf_para_id[re.sub(r"\D", "", cpf or "")] = pid
    pares = {
        (tel, nasc) for tel, nasc in db.session.query(Usuario.telefone, Paciente.data_nascimento)
        .join(Paciente, Paciente.usuario_id == Usuario.id).filter(_filtro_pacientes_da_empresa()).all()
    }
    vistos_cpf, vistos_par, saida = {}, {}, []
    for n, l in enumerate(linhas):
        nome = formatar_nome_proprio((l.get("nome") or "").strip())
        digitos = re.sub(r"\D", "", l.get("cpf") or "")
        cpf = f"{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}" if len(digitos) == 11 else (l.get("cpf") or "").strip()
        tel_texto = (l.get("telefone") or "").strip()
        tel_digitos = re.sub(r"\D", "", tel_texto)
        if tel_digitos.startswith("55") and len(tel_digitos) in (12, 13):
            tel_digitos = tel_digitos[2:]
        telefone = normalizar_telefone(tel_digitos) if tel_digitos else ""
        nasc_texto = (l.get("data_nascimento") or "").strip()
        nasc = _parse_data_nascimento(nasc_texto)
        problema = None
        if not nome:
            problema = "Falta o nome."
        elif not digitos:
            problema = "Falta o CPF."
        elif not validar_cpf(digitos):
            problema = "CPF inválido (confira os números)."
        elif not tel_digitos:
            problema = "Falta o telefone (sem ele o paciente não recebe as mensagens)."
        elif telefone_incompleto(tel_digitos):
            problema = "Telefone incompleto (DDD + número)."
        elif not nasc_texto:
            problema = "Falta a data de nascimento."
        elif not nasc or nasc > date.today() or nasc.year < 1900:
            problema = "Data de nascimento inválida (use DD/MM/AAAA)."
        elif digitos in vistos_cpf:
            problema = f"CPF repetido na lista (mesmo da linha {vistos_cpf[digitos]})."
        elif digitos in cpf_para_id and cpf_para_id[digitos] in do_escopo:
            problema = "Já é paciente desta empresa - será ignorado."
        elif digitos in cpf_para_id:
            problema = ("Já tem cadastro na plataforma (outra clínica). Use \"Novo paciente\" > CPF > "
                        "\"Importar para este grupo\" para este paciente.")
        elif (telefone, nasc) in pares or (telefone, nasc) in vistos_par:
            problema = "Já existe paciente com esse telefone e data de nascimento."
        vistos_cpf.setdefault(digitos, n + 1)
        if telefone and nasc:
            vistos_par.setdefault((telefone, nasc), n + 1)
        if tel_digitos and not telefone_incompleto(tel_digitos):
            tel_exibir = (f"({tel_digitos[:2]}) {tel_digitos[2:7]}-{tel_digitos[7:]}" if len(tel_digitos) == 11
                          else f"({tel_digitos[:2]}) {tel_digitos[2:6]}-{tel_digitos[6:]}")
        else:
            tel_exibir = tel_texto
        saida.append({"nome": nome, "cpf": cpf, "telefone": tel_exibir,
                      "data_nascimento": nasc.strftime("%d/%m/%Y") if nasc else nasc_texto,
                      "problema": problema, "_telefone": telefone, "_nasc": nasc, "_digitos": digitos})
    return saida


def _tela_conferir_pacientes(linhas, origem, mensagem=None):
    itens = _validar_linhas_pacientes(linhas)
    return render_template("medico/pacientes_importar_conferir.html", itens=itens, origem=origem, mensagem=mensagem,
                           validos=sum(1 for i in itens if not i["problema"]))


@medico_bp.route("/pacientes/importar/modelo")
@login_required
@staff_required
@permissao_required("perm_pacientes")
def pacientes_importar_modelo():
    from app.pacientes_importacao import modelo_xlsx

    return send_file(io.BytesIO(modelo_xlsx()), as_attachment=True, download_name="modelo_pacientes.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@medico_bp.route("/pacientes/importar/planilha", methods=["POST"])
@login_required
@staff_required
@permissao_required("perm_pacientes")
def pacientes_importar_planilha():
    """Passo 1: lê a planilha e mostra a conferência (nada é gravado)."""
    from app.pacientes_importacao import ErroImportacao, ler_planilha

    arquivo = request.files.get("arquivo")
    if not arquivo or not arquivo.filename:
        flash("Selecione a planilha (.xlsx ou .csv).", "danger")
        return redirect(url_for("medico.pacientes_lista"))
    try:
        linhas = ler_planilha(arquivo.stream.read(), arquivo.filename)
    except ErroImportacao as erro:
        flash(str(erro), "danger")
        return redirect(url_for("medico.pacientes_lista"))
    return _tela_conferir_pacientes(linhas, "planilha")


@medico_bp.route("/pacientes/importar/print", methods=["POST"])
@login_required
@staff_required
@permissao_required("perm_pacientes")
def pacientes_importar_print():
    """Passo 1 (por print): a IA lê a LISTA de pacientes do print e mostra a conferência
    (nada é gravado; a imagem não é guardada). Ver app.ia_print_paciente."""
    from app.ia_print_paciente import MAX_BYTES, ler_pacientes_do_print, tipo_da_imagem

    arquivo = request.files.get("imagem")
    conteudo = arquivo.stream.read(MAX_BYTES + 1) if arquivo else b""
    mime = tipo_da_imagem(conteudo) if conteudo else None
    if not conteudo or len(conteudo) > MAX_BYTES or not mime:
        flash("Envie uma imagem PNG, JPEG ou WebP de até 6 MB.", "danger")
        return redirect(url_for("medico.pacientes_lista"))
    resultado, usos = ler_pacientes_do_print(conteudo, mime)
    for uso in usos:
        registrar_chamada_ia("print_paciente", uso["provedor"], uso["modelo"], uso["entrada"], uso["saida"],
                             resultado["ok"], usuario_id=current_user.id)
    db.session.commit()
    if not resultado["ok"]:
        flash(resultado["erro"], "danger")
        return redirect(url_for("medico.pacientes_lista"))
    lidos = resultado["pacientes"]
    if not lidos:
        flash("Não encontrei pacientes nesse print." + (f" ({resultado['observacao']})" if resultado["observacao"] else ""), "warning")
        return redirect(url_for("medico.pacientes_lista"))
    aviso = None
    if len(lidos) > MAX_PACIENTES_PRINT:
        aviso = (f"O print tem {len(lidos)} pacientes; trouxe os {MAX_PACIENTES_PRINT} primeiros. Para listas grandes, "
                 "use a planilha (mais segura que a leitura de imagem).")
        lidos = lidos[:MAX_PACIENTES_PRINT]
    return _tela_conferir_pacientes(lidos, "print", aviso)


@medico_bp.route("/pacientes/importar/confirmar", methods=["POST"])
@login_required
@staff_required
@permissao_required("perm_pacientes")
def pacientes_importar_confirmar():
    """Passo 2: revalida as linhas marcadas (podem ter sido corrigidas na tela) e grava as
    válidas. As que ainda têm problema voltam para correção. Não manda boas-vindas por WhatsApp."""
    empresa = empresa_atual()
    marcados = [i for i in request.form.getlist("marcar") if i.isdigit()][:600]
    linhas = [{"nome": request.form.get(f"nome_{i}", ""), "cpf": request.form.get(f"cpf_{i}", ""),
               "telefone": request.form.get(f"telefone_{i}", ""), "data_nascimento": request.form.get(f"data_nascimento_{i}", "")}
              for i in marcados]
    if not linhas:
        flash("Nenhum paciente marcado para importar.", "warning")
        return redirect(url_for("medico.pacientes_lista"))
    itens = _validar_linhas_pacientes(linhas)
    gravados, restantes = 0, []
    for i, l in zip(itens, linhas):
        if i["problema"]:
            restantes.append(l)
            continue
        usuario = encontrar_conta_paciente(i["_telefone"], i["_nasc"])
        if not usuario:
            usuario = Usuario(nome=i["nome"], telefone=i["_telefone"], tipo="paciente")
            db.session.add(usuario)
            db.session.flush()
        paciente = Paciente(empresa_id=None, usuario_id=usuario.id, nome=i["nome"], cpf=i["cpf"],
                            data_nascimento=i["_nasc"], telefone=i["_telefone"])
        db.session.add(paciente)
        db.session.flush()
        _associar_paciente_ao_escopo_atual(paciente, empresa)
        gravados += 1
    db.session.commit()
    if not restantes:
        flash(f"{gravados} paciente(s) importado(s). Nenhuma mensagem de boas-vindas foi enviada.", "success")
        return redirect(url_for("medico.pacientes_lista"))
    return _tela_conferir_pacientes(restantes, "correcao", f"{gravados} paciente(s) importado(s). Os abaixo precisam de correção.")


@medico_bp.route("/pacientes/novo/print", methods=["POST"])
@login_required
@staff_required
@permissao_required("perm_pacientes")
def pacientes_novo_print():
    """Lê um print da tela de outro sistema e devolve os dados do paciente
    para PREENCHER o cadastro (nada é gravado aqui; a imagem não é guardada).
    Ver app.ia_print_paciente."""
    from app.ia_print_paciente import MAX_BYTES, ler_pacientes_do_print, tipo_da_imagem

    arquivo = request.files.get("imagem")
    conteudo = arquivo.stream.read(MAX_BYTES + 1) if arquivo else b""
    if not conteudo:
        return jsonify({"ok": False, "erro": "Nenhuma imagem recebida."}), 400
    if len(conteudo) > MAX_BYTES:
        return jsonify({"ok": False, "erro": "Imagem grande demais (máximo 6 MB)."}), 400
    mime = tipo_da_imagem(conteudo)
    if not mime:
        return jsonify({"ok": False, "erro": "Use uma imagem PNG, JPEG ou WebP."}), 400

    resultado, usos = ler_pacientes_do_print(conteudo, mime)
    for uso in usos:
        registrar_chamada_ia("print_paciente", uso["provedor"], uso["modelo"], uso["entrada"], uso["saida"],
                             resultado["ok"], usuario_id=current_user.id)
    db.session.commit()
    if not resultado["ok"]:
        return jsonify({"ok": False, "erro": resultado["erro"]}), 502
    pacientes = resultado["pacientes"]
    if not pacientes:
        return jsonify({"ok": False, "erro": "Não encontrei dados de paciente nesse print." + (
            f" ({resultado['observacao']})" if resultado["observacao"] else "")})
    paciente = pacientes[0]
    if len(pacientes) > 1:
        paciente["avisos"].insert(0, f"O print tem {len(pacientes)} pacientes; preenchi o primeiro ({paciente['nome']}). "
                                     "Envie um print por paciente.")
    return jsonify({"ok": True, "paciente": paciente})


@medico_bp.route("/pacientes/novo", methods=["GET", "POST"])
@login_required
@staff_required
@permissao_required("perm_pacientes")
def pacientes_novo():
    # Fatia 6: cadastrar paciente não depende mais de ter um Grupo - uma
    # conta solo cadastra pacientes normalmente, com escopo pessoal (ver
    # _associar_paciente_ao_escopo_atual/_filtro_pacientes_da_empresa).
    empresa = empresa_atual()

    # Busca por CPF ("importar paciente da plataforma"): antes de digitar
    # tudo de novo, a secretária consulta o CPF - se o paciente já tem
    # cadastro (global ou em outra clínica), é só importar.
    cpf_busca = request.args.get("cpf_busca", "").strip()
    encontrado = None
    busca_feita = False
    if request.method == "GET" and cpf_busca:
        busca_feita = True
        encontrado = _buscar_paciente_por_cpf_plataforma(cpf_busca)
        if encontrado and Paciente.query.filter(
            _filtro_pacientes_da_empresa(), Paciente.id == encontrado.id
        ).first():
            flash(f"{encontrado.nome} já é paciente desta empresa.", "warning")
            return redirect(url_for("medico.pacientes_lista"))
        if not encontrado:
            flash("CPF não encontrado na plataforma — preencha o cadastro completo abaixo.", "info")

    def _voltar_com_erro():
        """Erro no cadastro. Veio da janela "Novo paciente" da lista (pedido
        do Silvan, 2026-10-21)? Volta para a lista com a janela aberta e os
        campos preenchidos (o motivo já foi para o flash). Senão, mostra o
        formulário de página inteira, como sempre."""
        if request.form.get("origem") == "lista":
            session["novo_paciente_form"] = {
                c: request.form.get(c, "") for c in ("nome", "cpf", "telefone", "data_nascimento")
            }
            return redirect(url_for("medico.pacientes_lista", novo=1))
        return render_template(
            "medico/pacientes_form.html", paciente=None,
            cpf_busca=cpf_busca, encontrado=encontrado, busca_feita=busca_feita,
        )

    if request.method == "POST":
        # O paciente é cadastrado na EMPRESA - não se escolhe filial aqui
        # ("o cliente é só cliente"). A filial só é escolhida na hora de
        # marcar cada consulta (medico.agenda_novo).
        nome = formatar_nome_proprio(request.form.get("nome", ""))
        cpf = request.form.get("cpf", "").strip()
        telefone_digitado = request.form.get("telefone", "").strip()
        data_nascimento_str = request.form.get("data_nascimento", "").strip()
        telefone = normalizar_telefone(telefone_digitado)

        if not nome or not cpf or not telefone or not data_nascimento_str:
            flash("Nome, CPF, telefone e data de nascimento são obrigatórios.", "danger")
            return _voltar_com_erro()

        if not validar_cpf(cpf):
            flash("CPF inválido — confira os números digitados.", "danger")
            return _voltar_com_erro()

        # Telefone incompleto (ex.: "(27" digitado e enviado sem terminar)
        # não travava o envio - a máscara só formata o que foi digitado,
        # não garante que a pessoa terminou de digitar.
        if telefone_incompleto(telefone_digitado):
            flash("Telefone incompleto — digite o DDD e o número completos.", "danger")
            return _voltar_com_erro()

        data_nascimento = _parse_data_nascimento(data_nascimento_str)
        if not data_nascimento:
            flash("Data de nascimento inválida — use o formato DD/MM/AAAA.", "danger")
            return _voltar_com_erro()

        # Telefone não é único por pessoa - é normal uma família inteira
        # (pais e filhos, por exemplo) compartilhar o mesmo telefone de
        # contato, cada um com seu próprio cadastro de paciente. O login
        # de paciente (auth.login_paciente) já identifica a conta certa
        # por telefone + data de nascimento, não só telefone - então só
        # bloqueamos aqui se as duas coisas baterem ao mesmo tempo (mesma
        # pessoa cadastrada de novo). A unicidade que de fato importa
        # (garantida pelo banco) é por CPF, verificada logo abaixo.
        if (
            Paciente.query.join(Usuario, Paciente.usuario_id == Usuario.id)
            .filter(
                _filtro_pacientes_da_empresa(),
                Usuario.telefone == telefone,
                Paciente.data_nascimento == data_nascimento,
            )
            .first()
        ):
            flash("Já existe um paciente cadastrado com esse telefone e data de nascimento nesta empresa.", "danger")
            return _voltar_com_erro()

        # Fatia 5: o cadastro (Paciente) é único e GLOBAL por CPF - não dá
        # mais para criar um cadastro novo se o CPF já existe em QUALQUER
        # empresa (violaria a unicidade do banco). Se já existe cadastro
        # com este CPF, a secretária precisa usar "Buscar por CPF"/
        # medico.pacientes_importar em vez de preencher o form de novo.
        existente_global = _buscar_paciente_por_cpf_plataforma(cpf)
        if existente_global:
            if Paciente.query.filter(_filtro_pacientes_da_empresa(), Paciente.id == existente_global.id).first():
                flash("Já existe um paciente com esse CPF nesta empresa.", "danger")
            else:
                flash(
                    f"{existente_global.nome} já tem cadastro na plataforma (outra clínica) — use "
                    "\"Buscar por CPF\" no topo desta página para importá-lo.",
                    "warning",
                )
            return _voltar_com_erro()

        # Paciente não usa e-mail/senha para entrar — o acesso é feito
        # informando telefone e data de nascimento (ver auth.login_paciente).
        # CONTA ÚNICA: se essa pessoa já usa o app por outra empresa
        # (mesmo telefone + data de nascimento), reaproveita a conta dela
        # em vez de criar uma segunda - só o cadastro (Paciente) desta
        # empresa é novo. Ver encontrar_conta_paciente em app/models.py.
        usuario = encontrar_conta_paciente_por_cpf(cpf) or encontrar_conta_paciente(telefone, data_nascimento)
        if not usuario:
            usuario = Usuario(nome=nome, telefone=telefone, tipo="paciente")
            db.session.add(usuario)
            db.session.flush()

        # Fatia 5: cadastro GLOBAL (sem empresa_id) - a visibilidade para
        # esta empresa (e suas filiais) é dada pela associação
        # GrupoPaciente, criada logo abaixo, não mais por um campo direto
        # na tabela Paciente.
        paciente = Paciente(
            empresa_id=None,
            usuario_id=usuario.id,
            nome=nome,
            cpf=cpf,
            data_nascimento=data_nascimento,
            telefone=telefone,
        )
        db.session.add(paciente)
        db.session.flush()
        _associar_paciente_ao_escopo_atual(paciente, empresa)
        db.session.commit()

        # Pedido do Silvan (2026-09-06): mandar boas-vindas por WhatsApp já
        # no cadastro, pra ele salvar o número da clínica e saber que pode
        # tirar dúvidas por lá - falha aberta (sem template Meta configurado,
        # só é pulado, ver app.whatsapp_envio.enviar_boas_vindas_whatsapp).
        enviar_boas_vindas_whatsapp(paciente)

        flash(
            "Paciente cadastrado. Ele(a) pode acessar o sistema informando o CPF e a data de "
            "nascimento — não é necessário criar senha.",
            "success",
        )
        return redirect(url_for("medico.pacientes_lista"))

    return _voltar_com_erro()


@medico_bp.route("/pacientes/importar", methods=["POST"])
@login_required
@staff_required
@permissao_required("perm_pacientes")
def pacientes_importar():
    """Associa a ESTA empresa um paciente que já existe na plataforma
    (cadastro global ou de outra clínica), achado pelo CPF em
    pacientes_novo. Fatia 5: o cadastro (Paciente) é único e global - não
    cria uma cópia, só uma associação (GrupoPaciente) nova, então os dados
    de contato/endereço e o histórico em outras clínicas continuam sendo
    exatamente o mesmo cadastro (cada clínica ainda só vê os próprios
    agendamentos/perguntas, isso não muda)."""
    empresa = empresa_atual()
    origem = _buscar_paciente_por_cpf_plataforma(request.form.get("cpf", ""))
    if not origem:
        flash("CPF não encontrado na plataforma.", "danger")
        return redirect(url_for("medico.pacientes_novo"))

    ja_daqui = Paciente.query.filter(_filtro_pacientes_da_empresa(), Paciente.id == origem.id).first()
    if ja_daqui:
        flash(f"{origem.nome} já é paciente desta empresa.", "warning")
        return redirect(url_for("medico.pacientes_lista"))

    _associar_paciente_ao_escopo_atual(origem, empresa)
    db.session.commit()
    flash(
        f"{origem.nome} foi importado(a) da plataforma para esta empresa - o cadastro (contato) "
        "é o mesmo de sempre; o histórico dele(a) em outras clínicas continua lá (cada "
        "clínica vê só o que é dela).",
        "success",
    )
    return redirect(url_for("medico.pacientes_lista"))


@medico_bp.route("/pacientes/<int:paciente_id>/editar", methods=["GET", "POST"])
@login_required
@staff_required
@permissao_required("perm_pacientes")
def pacientes_editar(paciente_id):
    paciente = Paciente.query.filter(
        Paciente.id == paciente_id, _filtro_pacientes_da_empresa()
    ).first_or_404()

    if request.method == "POST":
        def _erro(msg):
            flash(msg, "danger")
            if request.form.get("origem") == "lista":
                # Reabre a janela de edição com o que foi digitado.
                session["editar_paciente_form"] = {
                    "id": paciente.id,
                    **{c: request.form.get(c, "") for c in ("nome", "cpf", "telefone", "observacoes")},
                }
                return redirect(url_for("medico.pacientes_lista"))
            return render_template("medico/pacientes_form.html", paciente=paciente)

        # CPF e telefone editáveis pela janela da lista (pedido do Silvan,
        # 2026-10-21). O cadastro do paciente é da plataforma inteira (vale
        # em todas as clínicas dele): o CPF tem que ser válido e não pode
        # ser de outro paciente; o telefone vai também para a conta de
        # acesso dele, como em paciente.meus_dados. Só mexe quando o campo
        # veio no formulário (a tela de página inteira não manda).
        novo_cpf = request.form.get("cpf")
        if novo_cpf is not None and re.sub(r"\D", "", novo_cpf) == re.sub(r"\D", "", paciente.cpf or ""):
            # Não mudou: não confere (cadastros antigos podem ter CPF que não
            # passa na conferência, e editar só o nome não pode travar).
            novo_cpf = None
        if novo_cpf is not None:
            novo_cpf = novo_cpf.strip()
            if not validar_cpf(novo_cpf):
                return _erro("CPF inválido — confira os números digitados.")
            outro = _buscar_paciente_por_cpf_plataforma(novo_cpf)
            if outro and outro.id != paciente.id:
                return _erro("Esse CPF já é de outro paciente cadastrado no MedIA.")
        telefone_digitado = request.form.get("telefone")
        novo_telefone = None
        if telefone_digitado is not None:
            novo_telefone = normalizar_telefone(telefone_digitado)
            if not novo_telefone or telefone_incompleto(telefone_digitado):
                return _erro("Telefone incompleto — digite o DDD e o número completos.")

        paciente.nome = formatar_nome_proprio(request.form.get("nome", "")) or paciente.nome
        paciente.observacoes = request.form.get("observacoes", "").strip() or None
        if novo_cpf is not None:
            paciente.cpf = novo_cpf
        if novo_telefone:
            paciente.telefone = novo_telefone
            if paciente.usuario and paciente.usuario.tipo == "paciente":
                paciente.usuario.telefone = novo_telefone
                for outro_cadastro in paciente.usuario.pacientes:
                    outro_cadastro.telefone = novo_telefone
        db.session.commit()
        flash("Cadastro do paciente atualizado.", "success")
        # Editado pela janela da lista de pacientes (pedido do Silvan,
        # 2026-10-21): volta para a lista, sem sair dela.
        if request.form.get("origem") == "lista":
            return redirect(url_for("medico.pacientes_lista"))
        return redirect(url_for("medico.pacientes_detalhe", paciente_id=paciente.id))

    return render_template("medico/pacientes_form.html", paciente=paciente)


@medico_bp.route("/pacientes/<int:paciente_id>")
@login_required
@staff_required
def pacientes_detalhe(paciente_id):
    paciente = Paciente.query.filter(
        Paciente.id == paciente_id, _filtro_pacientes_da_empresa()
    ).first_or_404()

    if eh_medico() and not current_user.perm_pacientes:
        tem_vinculo = Agendamento.query.filter_by(
            paciente_id=paciente.id, medico_id=current_user.id
        ).first()
        if not tem_vinculo:
            flash("Este paciente não tem agendamentos com você.", "danger")
            return redirect(url_for("medico.pacientes_lista"))

    return render_template("medico/pacientes_detalhe.html", paciente=paciente)


@medico_bp.route("/pacientes/<int:paciente_id>/agendamentos")
@login_required
@staff_required
def pacientes_agendamentos(paciente_id):
    """Janela "Todos os agendamentos" da lista de pacientes (pedido do
    Silvan, 2026-10-21): passados e futuros, só os deste grupo (ou da conta
    solo) - o cadastro do paciente é da plataforma inteira, e os de outras
    clínicas não aparecem. Médico sem perm_pacientes vê só os dele, mesma
    regra da lista. Devolve só o pedaço de HTML do conteúdo da janela."""
    paciente = Paciente.query.filter(
        Paciente.id == paciente_id, _filtro_pacientes_da_empresa()
    ).first_or_404()
    consulta = Agendamento.query.filter(
        Agendamento.paciente_id == paciente.id,
        filtro_escopo_atual(Agendamento.grupo_id, Agendamento.criado_por_id),
    )
    if eh_medico() and not current_user.perm_pacientes:
        consulta = consulta.filter(Agendamento.medico_id == current_user.id)
    agendamentos = consulta.order_by(Agendamento.data_hora.desc()).all()
    return render_template(
        "medico/_paciente_agendamentos.html", agendamentos=agendamentos, agora=agora_brasilia(),
    )


# ---------- Exames e preparo ----------

@medico_bp.route("/exames")
@login_required
@staff_required
def exames_lista():
    # Exames são dados de CONFIGURAÇÃO da empresa - a lista mostra os de
    # todas as filiais, mesmo pra quem não está vinculado a local nenhum.
    # Fatia 6: conta solo (sem Grupo) vê o próprio catálogo pessoal.
    query = Exame.query.filter(filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id))
    if eh_medico():
        query = query.filter(
            or_(Exame.medico_id == current_user.id, Exame.medicos_extra.any(id=current_user.id))
        )
    exames = query.order_by(Exame.nome).all()
    return render_template("medico/exames_lista.html", exames=exames, eh_medico=eh_medico())


@medico_bp.route("/exames/novo", methods=["GET", "POST"])
@login_required
@staff_required
def exames_novo():
    # Cadastro de exame é CONFIGURAÇÃO da empresa - não depende de o
    # usuário estar vinculado a alguma filial (ver _filiais_da_empresa).
    # Fatia 6: também não depende de haver Grupo nenhum - conta solo tem
    # seu próprio catálogo pessoal (ver filtro_escopo_atual).
    filiais = _filiais_da_empresa()
    medicos = medicos_das_filiais(filiais)
    modelos = PreparoModelo.query.filter(
        filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id)
    ).order_by(PreparoModelo.nome).all()
    # Mesmo padrão de dono de conteúdo clínico: o médico só pode escolher
    # (e, portanto, só vê no dropdown) os SEUS modelos de preparo ou os sem
    # dono registrado - não os de outro médico da empresa.
    if eh_medico():
        modelos = [m for m in modelos if m.pode_ser_editado_por(current_user)]

    # Último passo do checklist "Primeiros passos" (ver medico.atalhos
    # e preparo_modelos_novo, acessado pelo menu, não mais forçado após o
    # cadastro) - mesmo idioma de "wizard=1" via query/hidden.
    wizard = request.values.get("wizard") == "1"

    if request.method == "POST":
        # O cadastro de exame é genérico - só define nome/descrição/duração/
        # preparo, sem escolher filial nem médico responsável. Quem atende
        # esse exame em cada local (e com qual médico) é decidido depois, na
        # tela "Exames por filial" (medico.exames_por_filial), que é onde
        # médico e preço realmente variam por local de atendimento.
        # Fatia 6: sem Grupo (conta solo), o exame nasce sem grupo_id -
        # escopado por criado_por_id (ver Exame abaixo).
        filial = filiais[0] if filiais else None

        nome = request.form.get("nome", "").strip()
        descricao = request.form.get("descricao", "").strip()
        preparo_modelo_raw = request.form.get("preparo_modelo_id", "").strip()
        duracao_minutos = request.form.get("duracao_minutos", type=int)

        # medico_id continua obrigatório no banco (é quem aparece como
        # titular do exame) - se quem está cadastrando é médico, ele mesmo é
        # o responsável inicial; se é secretária, usamos o primeiro médico
        # disponível na empresa como responsável provisório, e a tela
        # "Exames por filial" (ou "editar exame") serve para corrigir isso
        # exame a exame, sem travar o cadastro pedindo essa escolha aqui.
        if eh_medico():
            medico_id = current_user.id
        elif medicos:
            medico_id = medicos[0].id
        else:
            flash("Cadastre um médico na equipe antes de criar exames.", "danger")
            return render_template("medico/exames_form.html", exame=None, medicos=medicos, modelos=modelos, wizard=wizard)

        # É obrigatório escolher uma opção no cadastro - mas a opção pode ser
        # "nenhum" (procedimento simples, sem instrução prévia, ex.: uma
        # consulta). O que não pode é deixar sem escolher nada.
        modelo = None
        if preparo_modelo_raw == "nenhum":
            modelo = None
        elif preparo_modelo_raw:
            # Modelo de preparo é genérico (vale para a empresa toda, não só
            # para uma filial) - qualquer modelo acessível ao usuário serve.
            modelo = next((m for m in modelos if str(m.id) == preparo_modelo_raw), None)
            if not modelo:
                flash("Escolha um modelo de preparo válido, ou \"Nenhum\".", "danger")
                return render_template("medico/exames_form.html", exame=None, medicos=medicos, modelos=modelos, wizard=wizard)
        else:
            flash("Escolha uma opção de modelo de preparo (pode ser \"Nenhum\").", "danger")
            return render_template("medico/exames_form.html", exame=None, medicos=medicos, modelos=modelos, wizard=wizard)

        if not nome:
            flash("Nome do exame é obrigatório.", "danger")
            return render_template("medico/exames_form.html", exame=None, medicos=medicos, modelos=modelos, wizard=wizard)

        if Exame.query.filter(
            filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id), Exame.nome == nome
        ).first():
            flash("Já existe um exame com esse nome.", "danger")
            return render_template("medico/exames_form.html", exame=None, medicos=medicos, modelos=modelos, wizard=wizard)

        # Preço fica de fora do cadastro genérico - é definido depois, por
        # local de atendimento, em "Exames por filial" (mesmo esquema que já
        # vale pra médico e pra associar o exame a mais de uma filial).
        exame = Exame(
            grupo_id=filial.id if filial else None,
            medico_id=medico_id, nome=nome, descricao=descricao,
            preparo_modelo_id=modelo.id if modelo else None, duracao_minutos=duracao_minutos,
            # medico_id acima é só um valor técnico/provisório pra passar
            # pela constraint do banco - não foi uma escolha de verdade
            # (nem quando é o próprio médico logado cadastrando, já que
            # não existe "médico principal" assumido automaticamente).
            # Só vira confirmado quando alguém escolhe de propósito em
            # "Exames por filial" (ver exames_por_filial_associar /
            # exames_por_filial_atualizar).
            medico_confirmado=False,
            # Cadastrar exame NÃO cria associação nenhuma: nasce só como
            # item de catálogo. A associação (exame + filial + médico +
            # preço) é criada de propósito na tela "Associar exames".
            associado=False,
            # DONO do exame: quem criou. Se for um médico, só ele edita o
            # cadastro e só ele pode ser associado a este exame (ver
            # Exame.pode_ser_editado_por / _dono_medico_do_exame).
            criado_por_id=current_user.id,
        )
        db.session.add(exame)
        db.session.commit()

        if wizard:
            flash(
                f"Tudo pronto, {current_user.nome}! O modelo de preparo e o exame já estão cadastrados. "
                'Defina o médico responsável e o preço deste exame em "Exames por filial" quando '
                "quiser começar a agendar.",
                "success",
            )
            return redirect(url_for("medico.primeiros_passos"))

        flash(
            "Exame cadastrado com sucesso. Defina o médico responsável e o preço em "
            '"Exames por filial", antes de agendar.',
            "success",
        )
        return redirect(url_for("medico.exames_lista"))

    return render_template("medico/exames_form.html", exame=None, medicos=medicos, modelos=modelos, wizard=wizard)


@medico_bp.route("/exames/<int:exame_id>/editar", methods=["GET", "POST"])
@login_required
@staff_required
def exames_editar(exame_id):
    query = Exame.query.filter(
        Exame.id == exame_id, filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id)
    )
    if eh_medico():
        query = query.filter(
            or_(Exame.medico_id == current_user.id, Exame.medicos_extra.any(id=current_user.id))
        )
    exame = query.first_or_404()
    # DONO do conteúdo clínico: exame criado por um médico só é editado
    # POR ELE (nem secretária, nem outro médico). Exames sem dono
    # registrado (antigos) seguem o comportamento antigo.
    if not exame.pode_ser_editado_por(current_user):
        flash(
            f"Só {exame.dono_medico.nome}, que criou este exame, e os médicos associados a ele podem editá-lo.",
            "danger",
        )
        return redirect(url_for("medico.exames_lista"))
    # Médico responsável é do GRUPO do exame, mas modelo de preparo é
    # genérico - vale qualquer modelo acessível ao usuário na empresa.
    medicos = _medicos_do_escopo_atual(exame.grupo)
    modelos = PreparoModelo.query.filter(
        filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id)
    ).order_by(PreparoModelo.nome).all()
    if eh_medico():
        modelos = [m for m in modelos if m.pode_ser_editado_por(current_user)]

    if request.method == "POST":
        exame.nome = request.form.get("nome", "").strip()
        exame.descricao = request.form.get("descricao", "").strip()
        exame.duracao_minutos = request.form.get("duracao_minutos", type=int)
        # O preço NÃO é editado aqui (de propósito - ver exames_form.html):
        # ele é específico de cada filial e passou a ser ajustado só pela
        # tela "Exames por filial" (medico.exames_por_filial_atualizar),
        # que deixa claro que é um valor por local, não do cadastro do
        # exame em si.
        # Reatribuir o médico RESPONSÁVEL principal saiu desta tela (fica
        # para uma funcionalidade própria, futura) - por ora só os médicos
        # EXTRAS continuam editáveis abaixo.
        # Já os médicos EXTRAS (outros médicos que também atendem este
        # exame) qualquer pessoa da equipe pode ajustar - inclusive um
        # médico editando o próprio exame - já que clínicas sem secretária
        # (só médicos) também precisam conseguir compartilhar um exame
        # entre colegas.
        # Desde 2026-10-21 (pedido do Silvan) o exame com dono médico também
        # pode ter outros médicos associados - ver "Médicos por preparo".
        medicos_extra_ids = {v for v in request.form.getlist("medicos_extra_ids", type=int) if v != exame.medico_id}
        exame.medicos_extra = [m for m in medicos if m.id in medicos_extra_ids]
        preparo_modelo_id = request.form.get("preparo_modelo_id", type=int)
        if preparo_modelo_id:
            modelo = next((m for m in modelos if m.id == preparo_modelo_id), None)
            if not modelo:
                flash("Escolha um modelo de preparo válido, ou deixe em branco se este procedimento não precisa de preparo.", "danger")
                return render_template("medico/exames_form.html", exame=exame, medicos=medicos, modelos=modelos)
            exame.preparo_modelo_id = modelo.id
        else:
            exame.preparo_modelo_id = None
        db.session.commit()
        flash("Exame atualizado.", "success")
        return redirect(url_for("medico.exames_lista"))

    return render_template("medico/exames_form.html", exame=exame, medicos=medicos, modelos=modelos)


@medico_bp.route("/exames/por-filial")
@login_required
@staff_required
def exames_por_filial():
    """Tela "Associar exames" - um cadastro BÁSICO de associações. Uma
    associação = um exame do catálogo do Grupo, com um médico responsável
    e um preço. A tela é uma lista simples (Exame, Médico, Preço) com um
    botão "Adicionar" que abre um formulário só com esses 3 campos:
    preencheu, salvou, pronto. Cada linha tem um "Editar" que reaproveita
    o mesmo formulário pra trocar médico/preço daquela associação.

    Fatia 5 (passo 4): esta tela era "Exame × Filial" porque uma empresa
    podia ter várias filiais e o mesmo exame precisava ser associado
    filial a filial. Isso não existe mais - o Grupo atual já é a única
    unidade (1 Grupo = 1 antiga filial), então "associar" deixou de
    precisar escolher ONDE; só falta médico e preço.

    Não existe "médico principal": todo mundo (médico ou secretária)
    segue o mesmo fluxo, escolhendo o médico responsável numa lista.
    Enquanto o médico de uma associação for só o valor técnico/provisório
    do cadastro genérico do exame (ver exames_novo), a linha mostra um
    aviso de "não confirmado" - escolher e salvar o médico aqui é o que
    confirma."""
    empresa = empresa_atual()
    exames_do_grupo = Exame.query.filter(filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id)).all()

    # A lista mostra só ASSOCIAÇÕES de verdade (associado=True) - o
    # cadastro genérico de exame cria só um item de catálogo
    # (associado=False), que não aparece aqui até alguém associar.
    associacoes = sorted(
        (e for e in exames_do_grupo if e.associado),
        key=lambda e: e.nome.lower(),
    )

    # O dropdown "Exame" do formulário lista os exames cadastrados
    # (inclusive os que ainda são só catálogo, sem nenhuma associação) -
    # mas quando quem está logado é médico, só aparecem os exames que são
    # DELE (ver Exame.dono_medico) ou que não têm dono médico registrado
    # (cadastro antigo/criado pela secretária). Isso evita o médico
    # escolher na lista um exame de outro médico e só descobrir depois,
    # ao tentar salvar, que a associação é rejeitada (ver
    # _dono_medico_do_exame, chamada em exames_por_filial_associar).
    # Secretária/dono continuam vendo todos, já que não são "donos" de
    # exame nenhum.
    if current_user.tipo == "medico":
        exames_visiveis = [
            e for e in exames_do_grupo
            if e.pode_ser_editado_por(current_user)
        ]
    else:
        exames_visiveis = exames_do_grupo
    nomes = sorted({e.nome for e in exames_visiveis})

    # O dropdown "Médico" segue a mesma lógica do "Exame" acima: quando
    # quem está logado é médico, só aparece ele mesmo — um médico só pode
    # ser o responsável pelos SEUS próprios exames (ver dono_medico), então
    # listar os colegas do grupo ali só confunde. Secretária/dono
    # continuam vendo todos, já que são quem de fato define qual médico
    # atende cada exame.
    medicos_disponiveis = _medicos_do_escopo_atual(empresa)
    if current_user.tipo == "medico":
        medicos_disponiveis = [m for m in medicos_disponiveis if m.id == current_user.id]

    # "Editar" de uma linha reaproveita o mesmo formulário, pré-preenchido
    # com a associação escolhida (exame fica fixo; só médico e preço são
    # editáveis).
    editar_id = request.args.get("editar", type=int)
    editar_exame = next((e for e in associacoes if e.id == editar_id), None)

    return render_template(
        "medico/exames_por_filial.html",
        associacoes=associacoes,
        nomes=nomes,
        medicos_disponiveis=medicos_disponiveis,
        editar_exame=editar_exame,
    )


def _dono_medico_do_exame(nome, empresa):
    """O médico DONO do exame com esse nome no escopo atual - quem criou o
    cadastro (ver Exame.criado_por_id). Um médico não pode ser associado
    a um exame do qual não é o dono. Retorna None quando o exame não tem
    dono médico registrado (cadastro antigo ou criado pela secretária) -
    nesse caso vale o comportamento antigo (qualquer médico do grupo)."""
    for e in Exame.query.filter(
        filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id), Exame.nome == nome
    ).all():
        dono = e.dono_medico
        if dono:
            return dono
    return None


@medico_bp.route("/exames/por-filial/associar", methods=["POST"])
@login_required
@staff_required
def exames_por_filial_associar():
    empresa = empresa_atual()
    nome = request.form.get("nome", "").strip()

    if not nome:
        flash("Escolha um exame válido.", "danger")
        return redirect(url_for("medico.exames_por_filial"))

    # Reforço no servidor da mesma regra do dropdown (ver exames_por_filial
    # acima): um médico só pode se escolher a si mesmo como responsável,
    # nunca um colega — mesmo que o exame não tenha dono registrado. Sem
    # isso, dava pra contornar a restrição do dropdown só editando o HTML.
    medico_escolhido_id = request.form.get("medico_id", type=int)
    if current_user.tipo == "medico" and medico_escolhido_id and medico_escolhido_id != current_user.id:
        flash("Você só pode se associar como responsável pelos seus próprios exames.", "danger")
        return redirect(url_for("medico.exames_por_filial"))

    # DONO do exame: se o exame foi criado por um médico, SÓ ELE pode ser
    # associado a este exame - vale tanto pra associação nova quanto pra
    # tentar adicionar outro médico a uma associação existente.
    dono = _dono_medico_do_exame(nome, empresa)
    if dono and medico_escolhido_id and medico_escolhido_id != dono.id:
        flash(
            f"O exame \"{nome}\" pertence a {dono.nome} (quem o criou) — só ele pode ser "
            "associado a este exame.",
            "danger",
        )
        return redirect(url_for("medico.exames_por_filial"))

    existente = Exame.query.filter(
        filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id), Exame.nome == nome
    ).first()
    if not existente:
        flash("Exame não encontrado.", "danger")
        return redirect(url_for("medico.exames_por_filial"))

    if existente.associado:
        # A associação já existe - mas um exame pode ter MAIS de um médico
        # (o responsável + outros que também o atendem). Se o médico
        # escolhido for novo, ele é ADICIONADO à associação existente
        # como médico extra, em vez de rejeitar.
        medicos_disponiveis = _medicos_do_escopo_atual(empresa)
        medico_novo = next((m for m in medicos_disponiveis if m.id == medico_escolhido_id), None)
        if not medico_novo:
            flash("Escolha um médico válido.", "danger")
            return redirect(url_for("medico.exames_por_filial"))

        if medico_novo.id == existente.medico_id or medico_novo in existente.medicos_extra:
            flash(f"\"{nome}\" já está associado com {medico_novo.nome}.", "warning")
            return redirect(url_for("medico.exames_por_filial"))

        existente.medicos_extra = list(existente.medicos_extra) + [medico_novo]
        db.session.commit()
        flash(
            f"{medico_novo.nome} foi adicionado(a) como médico que também atende \"{nome}\" "
            f"(responsável: {existente.medico.nome}).",
            "success",
        )
        return redirect(url_for("medico.exames_por_filial"))

    medicos_disponiveis = _medicos_do_escopo_atual(empresa)
    if not medico_escolhido_id or not any(m.id == medico_escolhido_id for m in medicos_disponiveis):
        flash("Escolha um médico válido.", "danger")
        return redirect(url_for("medico.exames_por_filial"))

    # O exame já existia como item de CATÁLOGO (cadastro genérico, sem
    # associação, ver exames_novo) - a associação promove esse mesmo
    # registro em vez de criar outro.
    existente.medico_id = medico_escolhido_id
    existente.medico_confirmado = True
    existente.associado = True
    db.session.commit()
    flash(f"\"{nome}\" associado com {existente.medico.nome} como responsável.", "success")
    return redirect(url_for("medico.exames_por_filial"))


@medico_bp.route("/exames/por-filial/<int:exame_id>/atualizar", methods=["POST"])
@login_required
@staff_required
def exames_por_filial_atualizar(exame_id):
    """Atualiza uma associação já existente - usada pelo "Editar" da tela
    de associações (medico.exames_por_filial). Exame e médico são
    editáveis. Também aceita ajustar os médicos extras quando o chamador
    manda atualizar_extras=1.

    Fatia 5 (passo 4): não existe mais "trocar de filial" (só há uma, o
    Grupo atual) - só o exame associado pode mudar, e continua travado
    quando já há agendamento marcado (mesmo motivo de antes)."""
    empresa = empresa_atual()
    exame = Exame.query.filter(
        Exame.id == exame_id, filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id)
    ).first_or_404()

    nome_novo = request.form.get("nome", "").strip() if "nome" in request.form else None
    mudou_exame = bool(nome_novo) and nome_novo != exame.nome
    if mudou_exame:
        if exame.agendamentos:
            flash(
                "Esta associação já tem agendamentos - não dá pra trocar o exame dela. "
                "Troque só o médico, ou exclua a associação (após tratar os agendamentos) e crie outra.",
                "danger",
            )
            return redirect(url_for("medico.exames_por_filial", editar=exame.id))

        ja_existe = Exame.query.filter(
            filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id), Exame.nome == nome_novo,
            Exame.id != exame.id, Exame.associado.is_(True),
        ).first()
        if ja_existe:
            flash(f"\"{nome_novo}\" já está associado.", "warning")
            return redirect(url_for("medico.exames_por_filial", editar=exame.id))

        # Os dados do exame (descrição/duração/acompanhante) vêm do
        # cadastro dele no Grupo - a associação passa a ser DESSE exame,
        # não é só uma troca de rótulo.
        origem = Exame.query.filter(
            filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id), Exame.nome == nome_novo, Exame.id != exame.id,
        ).first()
        if not origem:
            flash("Exame não encontrado.", "danger")
            return redirect(url_for("medico.exames_por_filial", editar=exame.id))
        nome_origem = origem.nome
        descricao_origem = origem.descricao
        duracao_origem = origem.duracao_minutos
        # Fatia 5: `origem` e `exame` agora sempre vivem no MESMO Grupo (não
        # existe mais outra filial pra abrigar cada um) - copiar o nome de
        # `origem` para `exame` sem removê-lo violaria a constraint única
        # (grupo_id, nome). `origem` só chega aqui como um item de
        # catálogo ainda não associado (ja_existe já garantiu que nenhuma
        # ASSOCIAÇÃO tem esse nome, e grupo_id+nome é único) - suas
        # referências opcionais (perguntas/chat) só perdem o vínculo, igual
        # à exclusão de associação (exames_por_filial_excluir).
        PerguntaPendente.query.filter_by(exame_id=origem.id).update({"exame_id": None})
        ChatMensagem.query.filter_by(exame_id=origem.id).update({"exame_id": None})
        db.session.delete(origem)
        db.session.flush()
        exame.nome = nome_origem
        exame.descricao = descricao_origem
        exame.duracao_minutos = duracao_origem
        # O modelo de preparo era do exame antigo - com a associação
        # apontando pra outro exame, não vale mais; fica pra revisar.
        exame.preparo_modelo_id = None
        exame.medicos_extra = []

    # Não existe "médico principal" - qualquer pessoa da equipe (médico
    # ou secretária) pode reatribuir o médico responsável aqui, escolhendo
    # numa lista igual a qualquer outro campo do formulário. Escolher (ou
    # confirmar) o médico aqui é o que torna esse valor "confirmado" -
    # antes disso, pode ter sido só um valor técnico/provisório do
    # cadastro genérico do exame (ver exames_novo).
    medico_id = request.form.get("medico_id", type=int)
    # DONO do exame: se o exame foi criado por um médico, só ELE pode ser
    # o médico da associação - mesma regra do associar.
    dono = _dono_medico_do_exame(exame.nome, empresa)
    if dono and medico_id and medico_id != dono.id:
        flash(
            f"O exame \"{exame.nome}\" pertence a {dono.nome} (quem o criou) — só ele pode ser "
            "associado a este exame.",
            "danger",
        )
        db.session.rollback()
        return redirect(url_for("medico.exames_por_filial", editar=exame.id))
    medicos_do_grupo = _medicos_do_escopo_atual(empresa)
    if medico_id and any(m.id == medico_id for m in medicos_do_grupo):
        exame.medico_id = medico_id
        exame.medico_confirmado = True

    if request.form.get("atualizar_extras") == "1":
        # Quem manda esse campo explicitamente pode ajustar os médicos
        # extras junto - as chamadas normais da tela de associação não
        # mandam, pra não mexer nos extras sem querer.
        medicos_extra_ids = {v for v in request.form.getlist("medicos_extra_ids", type=int) if v != exame.medico_id}
        if dono and medicos_extra_ids:
            # Exame com dono médico não aceita outros médicos associados.
            flash(
                f"O exame \"{exame.nome}\" pertence a {dono.nome} — outros médicos não podem "
                "ser associados a ele.",
                "danger",
            )
            db.session.rollback()
            return redirect(url_for("medico.exames_por_filial", editar=exame.id))
        exame.medicos_extra = [m for m in medicos_do_grupo if m.id in medicos_extra_ids]

    db.session.commit()
    flash(f"\"{exame.nome}\" atualizado.", "success")
    return redirect(url_for("medico.exames_por_filial"))


@medico_bp.route("/exames/por-filial/<int:exame_id>/excluir", methods=["POST"])
@login_required
@staff_required
def exames_por_filial_excluir(exame_id):
    """Exclui uma associação - botão "Excluir" do Editar na tela de
    associações. Associação com agendamento marcado não pode ser excluída
    (o agendamento aponta pra ela); trate os agendamentos primeiro.
    Perguntas e mensagens de chat antigas que citavam este exame são
    mantidas, só perdem o vínculo com ele."""
    exame = Exame.query.filter(
        Exame.id == exame_id, filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id)
    ).first_or_404()

    if exame.agendamentos:
        flash(
            f"\"{exame.nome}\" tem agendamento(s) - cancele/realize esses agendamentos antes de "
            "excluir a associação.",
            "danger",
        )
        return redirect(url_for("medico.exames_por_filial", editar=exame.id))

    # Referências opcionais (histórico) só perdem o vínculo - nada é apagado.
    PerguntaPendente.query.filter_by(exame_id=exame.id).update({"exame_id": None})
    ChatMensagem.query.filter_by(exame_id=exame.id).update({"exame_id": None})

    nome = exame.nome
    db.session.delete(exame)
    db.session.commit()
    flash(f"Associação de \"{nome}\" excluída.", "success")
    return redirect(url_for("medico.exames_por_filial"))


# ---------- Modelos de preparo (reaproveitáveis entre exames) ----------

@medico_bp.route("/preparo-modelos/aviso-mobile", methods=["GET", "POST"])
@login_required
@staff_required
def preparo_modelos_aviso_mobile():
    """Pedido do Silvan (2026-09-10): "Exames & preparo" também precisava
    aparecer no menu reduzido do celular (ver "Meus dados"/"Pacientes"/
    "Agendar exame" adicionados ao mesmo menu na mesma rodada), mas o
    CADASTRO MANUAL completo (todas as abas: cortes, medicamentos,
    alimentos etc.) é uma configuração "mais delicada" - o Silvan prefere
    que só seja feito pela versão web (computador), não pelo celular,
    porque o médico testando pelo celular (ver medico.testar_ia) poderia
    se perder tentando editar ali. Por isso, o item do menu no celular
    NÃO leva direto para medico.preparo_modelos_lista - leva para esta
    tela, que explica isso e oferece um botão de volta ao Painel. A tela
    real continua acessível normalmente pelo computador (e por link
    direto, se alguém precisar, já que não há bloqueio de verdade na
    rota - é só orientação de uso).

    Atualização (pedido do Silvan, 2026-09-11): IMPORTAR um PDF passou a
    ser permitido direto por aqui, mesmo no celular - é o que a própria
    mensagem de boas-vindas do WhatsApp orienta o médico a fazer (ver
    app.routes_auth.cadastro), e ele normalmente lê essa mensagem no
    celular, não no computador. Por isso esta tela ganhou o botão
    "Importar de um PDF" (reaproveitando o mesmo popup/JS de
    medico/preparo_modelo_form.html, extraído para o partial
    medico/_importar_preparo_pdf.html). Depois de extrair os dados, o
    médico é levado para a MESMA tela de revisão completa usada no
    computador (medico.preparo_modelos_importar_xlsx →
    _renderizar_revisao_de_preparo_importado) - não existe uma tela de
    revisão separada só para quem importou pelo celular; a ressalva
    acima (cadastro manual do zero é melhor no computador) continua
    valendo, só o caminho de importação por PDF deixou de ser
    bloqueado.

    Correção (2026-09-12, bug relatado pelo Silvan com print de "Method
    Not Allowed" no celular): o popup de importação (`_importar_preparo_
    pdf.html`) troca a página inteira por `document.write(html)` depois
    de extrair o PDF - isso substitui o CONTEÚDO da página pela tela de
    revisão completa (`preparo_modelo_form.html`, com o `<form id=
    "form-preparo">`), mas NÃO muda a URL na barra de endereço, que
    continua sendo esta aqui (`/preparo-modelos/aviso-mobile`). E esse
    `<form>` não tem `action` definido de propósito (funciona em
    `/preparo-modelos/novo` e em `/preparo-modelos/<id>/editar` sem
    precisar saber qual delas é, cada um submetendo pra si mesmo) - então,
    ao clicar em "Salvar" depois de importar pelo celular, o navegador
    envia o POST pra ESTA rota, que só aceitava GET. Correção: aceitar
    POST aqui também e delegar pra mesma lógica de criação de
    medico.preparo_modelos_novo (nunca existe `modelo` para editar nesse
    caminho - a importação pelo celular só cria modelo NOVO, nunca edita
    um existente)."""
    # Pedido do Silvan (2026-10-24): o celular passou a ter a tela completa
    # (menu leva a medico.preparo_modelos_lista). Esta rota fica só para
    # links antigos (GET vai para a lista) e para o "Salvar" de uma
    # importação aberta por aqui (POST, ver acima).
    if request.method == "POST":
        return preparo_modelos_novo()
    return redirect(url_for("medico.preparo_modelos_lista"))


@medico_bp.route("/preparo-modelos")
@login_required
@staff_required
def preparo_modelos_lista():
    modelos = (
        PreparoModelo.query.filter(filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id))
        .order_by(PreparoModelo.nome).all()
    )
    # Mesmo padrão do dono de conteúdo clínico usado em "Exames"/"Associar
    # exames" (ver Exame.dono_medico): um médico só ENXERGA os modelos de
    # preparo que são dele ou que não têm dono médico registrado (legado/
    # criado pela secretária) - não só a edição já era bloqueada, a lista
    # inteira não deveria nem mostrar o conteúdo clínico de outro médico.
    # Secretária/dono continuam vendo todos.
    if eh_medico():
        modelos = [m for m in modelos if m.pode_ser_editado_por(current_user)]
    return render_template("medico/preparo_modelos_lista.html", modelos=modelos)


# ---------- Médicos por preparo (pedido do Silvan, 2026-10-21) ----------

def _pode_associar_medicos(modelo):
    """Secretária (e quem não é médico) associa médicos a qualquer preparo
    do grupo; médico, só aos preparos que ele pode editar (o dele ou um
    em que já foi associado)."""
    return not eh_medico() or modelo.pode_ser_editado_por(current_user)


@medico_bp.route("/preparos/medicos")
@login_required
@staff_required
@permissao_required("perm_medicos_preparo")
def preparos_medicos():
    """Um mesmo exame, com o mesmo preparo, pode ser feito por mais de um
    médico. Aqui se escolhe quais médicos fazem cada preparo: eles passam
    a atender os exames que usam esse preparo (Exame.medicos_extra - agenda,
    perguntas e listas já respeitam isso) e também podem editar o preparo
    (PreparoModelo.pode_ser_editado_por)."""
    grupo = empresa_atual()
    modelos = (
        PreparoModelo.query.filter(filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id))
        .order_by(PreparoModelo.nome).all()
    )
    modelos = [m for m in modelos if _pode_associar_medicos(m)]
    medicos = _medicos_do_escopo_atual(grupo) if grupo else []
    linhas = []
    for m in modelos:
        principais = {e.medico_id for e in m.exames if e.medico_id}
        associados = {u.id for e in m.exames for u in e.medicos_extra} - principais
        linhas.append({"modelo": m, "principais": principais, "associados": associados})
    return render_template("medico/preparos_medicos.html", linhas=linhas, medicos=medicos)


@medico_bp.route("/preparos/<int:modelo_id>/medicos", methods=["POST"])
@login_required
@staff_required
@permissao_required("perm_medicos_preparo")
def preparos_medicos_salvar(modelo_id):
    modelo = PreparoModelo.query.filter(
        PreparoModelo.id == modelo_id, filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id)
    ).first_or_404()
    if not _pode_associar_medicos(modelo):
        flash("Você não pode mudar os médicos deste preparo.", "danger")
        return redirect(url_for("medico.preparos_medicos"))
    if not modelo.exames:
        flash("Este preparo ainda não tem exame - edite e salve o preparo uma vez para criar o exame.", "warning")
        return redirect(url_for("medico.preparos_medicos"))
    grupo = empresa_atual()
    medicos = _medicos_do_escopo_atual(grupo) if grupo else []
    escolhidos = set(request.form.getlist("medico_ids", type=int))
    # O médico principal de cada exame continua sempre - só os associados mudam.
    for exame in modelo.exames:
        exame.medicos_extra = [m for m in medicos if m.id in escolhidos and m.id != exame.medico_id]
    db.session.commit()
    flash(f"Médicos do preparo \"{modelo.nome}\" atualizados.", "success")
    return redirect(url_for("medico.preparos_medicos"))


def _salvar_cortes_e_medicamentos(modelo, form):
    """Substitui os cortes e medicamentos suspensos de um modelo pelos
    valores enviados no formulário (listas paralelas de campos
    repetidos — sem depender de JS framework, só de inputs com o mesmo
    name, na mesma ordem)."""
    for corte in list(modelo.cortes):
        db.session.delete(corte)
    descricoes = form.getlist("corte_descricao[]")
    horas = form.getlist("corte_horas[]")
    for descricao, hora_str in zip(descricoes, horas):
        descricao = descricao.strip()
        if not descricao or not hora_str.strip():
            continue
        try:
            horas_antes = int(hora_str)
        except ValueError:
            continue
        db.session.add(PreparoCorte(preparo_modelo=modelo, descricao=descricao, horas_antes=horas_antes))

    for medsusp in list(modelo.medicamentos_suspensos):
        db.session.delete(medsusp)
    nomes_medicamento = form.getlist("medicamento_nome[]")
    dias_lista = form.getlist("medicamento_dias[]")
    obs_lista = form.getlist("medicamento_obs[]")
    categoria_lista = form.getlist("medicamento_categoria[]")
    for nome_medicamento, dias_str, obs, categoria in zip(
        nomes_medicamento, dias_lista,
        obs_lista + [""] * len(dias_lista),
        categoria_lista + [""] * len(dias_lista),
    ):
        nome_medicamento = nome_medicamento.strip()
        if not nome_medicamento or not dias_str.strip():
            continue
        try:
            dias_antes = int(dias_str)
        except ValueError:
            continue
        categoria = categoria.strip()
        medicamento = Medicamento.query.filter(db.func.lower(Medicamento.nome) == nome_medicamento.lower()).first()
        if not medicamento:
            # Catálogo compartilhado da plataforma — se não existir ainda,
            # cria na hora, já com esse prazo como padrão sugerido.
            medicamento = Medicamento(nome=nome_medicamento, dias_padrao_suspensao=dias_antes, categoria=categoria or None)
            db.session.add(medicamento)
            db.session.flush()
        elif categoria:
            # Não apaga uma categoria já cadastrada por outra clínica só
            # porque esta tela deixou o campo em branco — só atualiza
            # quando uma categoria foi de fato informada.
            medicamento.categoria = categoria
        db.session.add(PreparoMedicamentoSuspenso(
            preparo_modelo=modelo, medicamento_id=medicamento.id, dias_antes=dias_antes,
            observacao=obs.strip() or None,
        ))

    for mantido in list(modelo.medicamentos_mantidos):
        db.session.delete(mantido)
    nomes_mantido = form.getlist("mantido_nome[]")
    obs_mantido = form.getlist("mantido_obs[]")
    for nome_mantido, obs in zip(nomes_mantido, obs_mantido + [""] * len(nomes_mantido)):
        nome_mantido = nome_mantido.strip()
        if not nome_mantido:
            continue
        db.session.add(PreparoMedicamentoMantido(
            preparo_modelo=modelo, nome=nome_mantido, observacao=obs.strip() or None,
        ))

    for info in list(modelo.informacoes_gerais):
        db.session.delete(info)
    textos_info = form.getlist("info_geral[]")
    horas_info = form.getlist("info_geral_horas[]")
    dias_info = form.getlist("info_geral_dias[]")
    hora_exata_info = form.getlist("info_geral_hora_exata[]")
    for texto, horas_str, dias_str, hora_exata_str in zip(
        textos_info,
        horas_info + [""] * len(textos_info),
        dias_info + [""] * len(textos_info),
        hora_exata_info + [""] * len(textos_info),
    ):
        texto = texto.strip()
        if not texto:
            continue
        horas_antes = None
        if horas_str.strip():
            try:
                horas_antes = int(horas_str)
            except ValueError:
                horas_antes = None
        dias_antes = None
        if dias_str.strip():
            try:
                dias_antes = int(dias_str)
            except ValueError:
                dias_antes = None
        hora_exata = None
        if hora_exata_str.strip():
            try:
                hora_exata = datetime.strptime(hora_exata_str.strip(), "%H:%M").time()
            except ValueError:
                hora_exata = None
        db.session.add(PreparoInfoGeral(
            preparo_modelo=modelo, texto=texto,
            horas_antes=horas_antes, dias_antes=dias_antes, hora_exata=hora_exata,
        ))

    for alimento in list(modelo.alimentos):
        db.session.delete(alimento)
    nomes_alimento = form.getlist("alimento_nome[]")
    tipos_alimento = form.getlist("alimento_tipo[]")
    horas_alimento = form.getlist("alimento_horas[]")
    dias_alimento = form.getlist("alimento_dias[]")
    for nome_alimento, tipo, horas_str, dias_str in zip(
        nomes_alimento, tipos_alimento,
        horas_alimento + [""] * len(nomes_alimento),
        dias_alimento + [""] * len(nomes_alimento),
    ):
        nome_alimento = nome_alimento.strip()
        if not nome_alimento:
            continue
        horas_str = horas_str.strip()
        horas_antes = None
        if horas_str:
            try:
                horas_antes = int(horas_str)
            except ValueError:
                horas_antes = None
        dias_str = dias_str.strip()
        dias_antes = None
        # Horas e dias são mutuamente excludentes — se as duas vierem
        # preenchidas (não deveria acontecer pela UI), prioriza horas.
        if dias_str and horas_antes is None:
            try:
                dias_antes = int(dias_str)
            except ValueError:
                dias_antes = None
        db.session.add(PreparoAlimento(
            preparo_modelo=modelo, nome=nome_alimento,
            permitido=(tipo == "permitido"), horas_antes=horas_antes, dias_antes=dias_antes,
        ))

    for exame_anterior in list(modelo.exames_anteriores_proibidos):
        db.session.delete(exame_anterior)
    nomes_exame_anterior = form.getlist("exame_anterior_nome[]")
    dias_exame_anterior = form.getlist("exame_anterior_dias[]")
    for nome_exame, dias_str in zip(
        nomes_exame_anterior, dias_exame_anterior + [""] * len(nomes_exame_anterior)
    ):
        nome_exame = nome_exame.strip()
        if not nome_exame:
            continue
        dias_str = dias_str.strip()
        dias_antes = None
        if dias_str:
            try:
                dias_antes = int(dias_str)
            except ValueError:
                dias_antes = None
        db.session.add(PreparoExameAnterior(
            preparo_modelo=modelo, nome=nome_exame, dias_antes=dias_antes,
        ))


def _inteiro_ou_none(valor):
    try:
        return int(str(valor).strip())
    except (TypeError, ValueError):
        return None


def _sugestao_do_formulario(form):
    """O que foi preenchido no formulário de preparo, no mesmo formato da
    sugestão de importação - para o formulário voltar COMPLETO quando o
    salvar falha (ex.: nome repetido). Antes só o nome e o texto voltavam e
    todo o resto (cortes, medicamentos, alimentos...) era perdido, inclusive
    o que a importação do PDF tinha preenchido (2026-10-26)."""
    def linhas(*campos):
        listas = [form.getlist(c) for c in campos]
        total = max((len(l) for l in listas), default=0)
        return [tuple((l[k] if k < len(l) else "") for l in listas) for k in range(total)]

    return {
        "_do_formulario": True,
        "nome_sugerido": form.get("nome", ""),
        "instrucoes": form.get("instrucoes", ""),
        "observacoes_medicamentos": form.get("observacoes_medicamentos", ""),
        "cortes": [{"descricao": d, "horas_antes": _inteiro_ou_none(h)}
                   for d, h in linhas("corte_descricao[]", "corte_horas[]") if d.strip()],
        "medicamentos": [{"nome": n, "categoria": c, "dias_antes": _inteiro_ou_none(d), "observacao": o}
                         for n, c, d, o in linhas("medicamento_nome[]", "medicamento_categoria[]", "medicamento_dias[]", "medicamento_obs[]")
                         if n.strip()],
        "medicamentos_mantidos": [{"nome": n, "observacao": o} for n, o in linhas("mantido_nome[]", "mantido_obs[]") if n.strip()],
        "informacoes_gerais": [{"texto": t, "horas_antes": _inteiro_ou_none(h), "dias_antes": _inteiro_ou_none(d), "hora_exata": x}
                               for t, h, d, x in linhas("info_geral[]", "info_geral_horas[]", "info_geral_dias[]", "info_geral_hora_exata[]")
                               if t.strip()],
        "alimentos": [{"nome": n, "permitido": t == "permitido", "horas_antes": _inteiro_ou_none(h), "dias_antes": _inteiro_ou_none(d)}
                      for n, t, h, d in linhas("alimento_nome[]", "alimento_tipo[]", "alimento_horas[]", "alimento_dias[]") if n.strip()],
        "exames_anteriores": [{"nome": n, "dias_antes": _inteiro_ou_none(d)}
                              for n, d in linhas("exame_anterior_nome[]", "exame_anterior_dias[]") if n.strip()],
    }


def _tipos_exame_ativos():
    """Tipos de exame ativos (dropdown "Tipo de exame" do cadastro de
    preparo) na ordem definida pelo dono - ver app.models.TipoExame."""
    return tipos_exame_ordenados(apenas_ativos=True)


def _ler_tipo_exame(form, obrigatorio, tipo_atual_id=None):
    """Lê e valida o campo "tipo_exame_id" do formulário de preparo. Devolve
    (tipo_exame_id, mensagem_de_erro) - a mensagem é None quando está tudo
    certo. É obrigatório escolher um tipo só quando `obrigatorio` E existe
    pelo menos um tipo ativo cadastrado (ambiente sem a lista, como o banco
    de testes, não fica travado). O tipo que o preparo JÁ tem continua
    válido mesmo se o dono o inativou depois (não obriga a trocar)."""
    bruto = (form.get("tipo_exame_id") or "").strip()
    ativos = _tipos_exame_ativos()
    if bruto == "outro":
        # "Não encontrei o meu exame": o preparo fica sem tipo por enquanto e
        # o nome digitado vira uma sugestão para o dono (ver
        # _registrar_sugestao_tipo). O nome é obrigatório.
        if not (form.get("tipo_exame_outro") or "").strip():
            return None, "Informe o nome do exame que você não encontrou na lista."
        return None, None
    if not bruto:
        if obrigatorio and ativos:
            return None, "Escolha o tipo de exame do preparo."
        return None, None
    try:
        tipo_id = int(bruto)
    except ValueError:
        return None, "Tipo de exame inválido."
    if tipo_id == tipo_atual_id:
        return tipo_id, None
    if not any(t.id == tipo_id for t in ativos):
        return None, "Tipo de exame inválido."
    return tipo_id, None


def _falta_especialidade_do_medico(form):
    """Médico precisa informar a especialidade no preparo (pedido do Silvan,
    2026-10-21): desde 2026-10-19 ela não é mais pedida no cadastro e este
    formulário é onde ele a informa. Só vale quando o campo está na tela
    (médico, com a lista de tipos de exame)."""
    return eh_medico() and "especialidade" in form and not especialidade_valida(form.get("especialidade"))


def _atualizar_especialidade_do_medico(form):
    """O campo "Especialidade" do cadastro de preparo é a do PRÓPRIO médico
    logado: se ele escolheu outra (ou preencheu pela 1ª vez), atualiza o
    cadastro dele. Só vale para médico e só para valores da lista."""
    if not eh_medico() or "especialidade" not in form:
        return
    nova = especialidade_valida(form.get("especialidade"))
    if nova and nova != current_user.especialidade:
        current_user.especialidade = nova


def _registrar_sugestao_tipo(form, modelo):
    """Se o médico escolheu "Não encontrei o meu exame", grava (ou reaproveita
    a pendente de mesmo nome) a sugestão para o dono e liga o preparo a ela.
    Escolhendo um tipo da lista, desfaz qualquer ligação anterior."""
    if (form.get("tipo_exame_id") or "").strip() != "outro":
        modelo.tipo_exame_sugestao_id = None
        return
    nome = " ".join((form.get("tipo_exame_outro") or "").split())[:150]
    if not nome:
        return
    sugestao = TipoExameSugestao.query.filter(
        func.lower(TipoExameSugestao.nome) == nome.lower(), TipoExameSugestao.status == "pendente"
    ).first()
    if not sugestao:
        sugestao = TipoExameSugestao(
            nome=nome, especialidade=current_user.especialidade or None,
            autor_usuario_id=current_user.id, autor_nome=current_user.nome, status="pendente",
        )
        db.session.add(sugestao)
        db.session.flush()
    modelo.tipo_exame_sugestao_id = sugestao.id
    modelo.tipo_exame_id = None


@medico_bp.route("/preparo-modelos/novo", methods=["GET", "POST"])
@login_required
@staff_required
def preparo_modelos_novo():
    # Modelo de preparo é CONFIGURAÇÃO da empresa - quem configura não
    # precisa estar vinculado a local nenhum (era exatamente esse o bug:
    # o fundador sem vínculo perdia o formulário inteiro com um aviso de
    # "nenhum local cadastrado", mesmo com a empresa tendo locais).
    filiais = _filiais_da_empresa()
    # Restruturação de 2026-09 (pedido do Silvan): "modelo de preparo",
    # "exame" e "associar exame a médico" viraram uma coisa só nesta tela -
    # ao salvar o modelo, um Exame com o MESMO nome nasce junto, já
    # associado ao médico responsável (ver mais abaixo). As telas antigas
    # de Exame/"Exames por filial" continuam existindo no código (rotas
    # exames_*, mesmo padrão já usado para equipe_lista/filiais_lista - ver
    # comentário em base.html), só não têm mais link no menu nem no wizard.
    medicos = medicos_das_filiais(filiais)
    sugestao = None
    if request.method == "GET" and request.args.get("de_importacao"):
        sugestao = session.pop("preparo_sugestao_importada", None)

    # Passo do checklist "Primeiros passos" (ver medico.atalhos) -
    # viajado via query string no GET e hidden field no POST (mesmo idioma
    # já usado pelo campo "origem" em perguntas_responder). Acessado pelo
    # menu, a qualquer momento - não é mais forçado logo após o cadastro.
    wizard = request.values.get("wizard") == "1"

    def _rerender_novo():
        return render_template(
            "medico/preparo_modelo_form.html", modelo=None, sugestao=_sugestao_do_formulario(request.form),
            medicamentos_catalogo=Medicamento.query.order_by(Medicamento.nome).all(),
            wizard=wizard, medicos=medicos, eh_medico_logado=eh_medico(),
            tipos_exame=_tipos_exame_ativos(),
        )

    if request.method == "POST":
        # Modelo de preparo é genérico - não pertence a uma filial específica,
        # e sim à empresa como um todo (fica disponível em qualquer exame de
        # qualquer local de atendimento). O campo clinica_id continua
        # existindo no banco só por exigência técnica da FK/constraint atual;
        # usamos a primeira filial acessível do usuário sem expor essa
        # escolha na tela.
        # Fatia 6: sem Grupo (conta solo), o modelo nasce sem grupo_id -
        # escopado por criado_por_id (ver PreparoModelo abaixo).
        filial = filiais[0] if filiais else None

        nome = request.form.get("nome", "").strip()
        instrucoes = request.form.get("instrucoes", "").strip()
        observacoes_medicamentos = request.form.get("observacoes_medicamentos", "").strip()
        # Campos do Exame (ver models.py) preenchidos direto nesta tela -
        # antes viviam só no cadastro de exame separado (exames_novo).
        duracao_minutos = request.form.get("duracao_minutos", type=int)

        if not nome or not instrucoes:
            flash("Nome do modelo e instruções são obrigatórios.", "danger")
            return _rerender_novo()

        if _falta_especialidade_do_medico(request.form):
            flash("Informe a sua especialidade.", "danger")
            return _rerender_novo()

        tipo_exame_id, erro_tipo = _ler_tipo_exame(request.form, obrigatorio=True)
        if erro_tipo:
            flash(erro_tipo, "danger")
            return _rerender_novo()

        if PreparoModelo.query.filter(
            filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id), PreparoModelo.nome == nome
        ).first():
            flash("Já existe um modelo de preparo com esse nome.", "danger")
            return _rerender_novo()

        # O nome do modelo também vira o nome do Exame criado automaticamente
        # logo abaixo - por isso precisa ser único também entre os exames,
        # não só entre os modelos de preparo (decisão do Silvan: nesse caso
        # é melhor barrar e pedir outro nome do que criar um exame
        # duplicado/confuso).
        if Exame.query.filter(
            filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id), Exame.nome == nome
        ).first():
            flash(
                "Já existe um exame com esse nome. Escolha um nome diferente para o modelo de preparo "
                "(o mesmo nome é usado para criar o exame automaticamente).",
                "danger",
            )
            return _rerender_novo()

        # Médico responsável pelo exame criado junto: se quem cadastra é
        # médico, é ele mesmo, sem perguntar nada (decisão do Silvan). Se é
        # dono/secretária, o campo aparece pra escolher - mas não bloqueia o
        # cadastro se ficar em branco (mesma tolerância que o cadastro
        # genérico de exame já tinha): cai num médico provisório
        # (medico_confirmado=False), corrigível depois ao editar o modelo.
        medico_confirmado = True
        if eh_medico():
            medico_id = current_user.id
        elif medicos:
            medico_id_raw = request.form.get("medico_id", "").strip()
            medico_escolhido = next((m for m in medicos if str(m.id) == medico_id_raw), None)
            if medico_escolhido:
                medico_id = medico_escolhido.id
            else:
                medico_id = medicos[0].id
                medico_confirmado = False
        else:
            flash("Cadastre um médico na equipe antes de criar um modelo de preparo.", "danger")
            return _rerender_novo()

        modelo = PreparoModelo(
            grupo_id=filial.id if filial else None,
            nome=nome, instrucoes=instrucoes,
            observacoes_medicamentos=observacoes_medicamentos or None,
            tipo_exame_id=tipo_exame_id,
            # DONO do modelo: quem criou. Se for um médico, só ele
            # edita/remove (ver PreparoModelo.pode_ser_editado_por).
            criado_por_id=current_user.id,
        )
        db.session.add(modelo)
        db.session.flush()
        _registrar_sugestao_tipo(request.form, modelo)
        _atualizar_especialidade_do_medico(request.form)
        _salvar_cortes_e_medicamentos(modelo, request.form)

        # Exame gêmeo do modelo: nasce já ASSOCIADO de verdade (não existe
        # mais o estado "catálogo", que a tela antiga de cadastro genérico
        # de exame criava) - só "medico_confirmado" pode ficar False, se
        # ninguém escolheu o médico de propósito (ver comentário acima).
        exame = Exame(
            grupo_id=filial.id if filial else None,
            medico_id=medico_id, nome=nome, descricao="",
            preparo_modelo_id=modelo.id,
            duracao_minutos=duracao_minutos,
            medico_confirmado=medico_confirmado,
            associado=True,
            criado_por_id=current_user.id,
        )
        db.session.add(exame)
        db.session.commit()

        # Pedido do Silvan (2026-09-10): avisa o médico, no próprio
        # WhatsApp, que já pode testar - toda vez que cadastra um preparo
        # (não só no primeiro), decisão do Silvan. Só quando quem cadastra
        # é o PRÓPRIO médico (eh_medico()) - se foi o dono/secretária quem
        # cadastrou em nome de um médico da equipe, não faz sentido mandar
        # essa mensagem pro médico sem ele ter feito nada agora.
        if eh_medico():
            enviar_preparo_cadastrado_whatsapp(current_user)
            # Pedido do Silvan (2026-10-01): o mesmo aviso (próximo passo)
            # também no sininho, para quem não recebe/não vê o WhatsApp.
            # Falha aqui nunca derruba o cadastro do preparo.
            try:
                db.session.add(Notificacao(
                    usuario_id=current_user.id, tipo="preparo_cadastrado",
                    titulo="Modelo de preparo cadastrado",
                    mensagem=(
                        "Seu modelo de preparo foi cadastrado. Próximo passo: crie um agendamento "
                        "para o seu paciente de teste (criado com o seu nome) e continue os testes."
                    ),
                    link_endpoint="medico.agenda_novo",
                    # Abre como popup até o "Entendi" (pedido do Silvan, 2026-10-27).
                    popup=True,
                ))
                db.session.commit()
            except Exception:
                db.session.rollback()

        erro_pdf = aplicar_pdf_original(modelo, request.form, request.files)
        if erro_pdf:
            flash(f"{erro_pdf} O modelo foi salvo sem ele.", "warning")
        _gerar_paginas_se_pdf_novo(modelo)
        flash("Modelo de preparo cadastrado com sucesso — o exame correspondente também foi criado.", "success")
        if wizard:
            return redirect(url_for("medico.primeiros_passos"))
        return redirect(url_for("medico.preparo_modelos_lista"))

    return render_template(
        "medico/preparo_modelo_form.html", modelo=None, sugestao=sugestao,
        medicamentos_catalogo=Medicamento.query.order_by(Medicamento.nome).all(),
        wizard=wizard, medicos=medicos, eh_medico_logado=eh_medico(),
        tipos_exame=_tipos_exame_ativos(),
    )


@medico_bp.route("/preparo-modelos/<int:modelo_id>/editar", methods=["GET", "POST"])
@login_required
@staff_required
def preparo_modelos_editar(modelo_id):
    modelo = PreparoModelo.query.filter(
        PreparoModelo.id == modelo_id, filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id)
    ).first_or_404()
    # DONO do conteúdo clínico: modelo criado por um médico só é editado
    # POR ELE. Modelos sem dono registrado (antigos) seguem como antes.
    if not modelo.pode_ser_editado_por(current_user):
        flash(
            f"Só {modelo.dono_medico.nome}, que criou este modelo de preparo, e os médicos associados a ele podem editá-lo.",
            "danger",
        )
        return redirect(url_for("medico.preparo_modelos_lista"))

    filiais = _filiais_da_empresa()
    medicos = medicos_das_filiais(filiais)
    # Restruturação de 2026-09: o exame "gêmeo" deste modelo (mesmo nome,
    # ver preparo_modelos_novo) só é editado por aqui quando o vínculo é 1
    # para 1. Modelos antigos compartilhados por vários exames ao mesmo
    # tempo (ex.: os 3 substratos do Teste de Hidrogênio, ver seed.py)
    # continuam existindo como estão - os campos de exame ficam
    # ocultos/bloqueados nesse caso (decisão do Silvan: evitar editar em
    # massa por engano; para separar, peça suporte). Modelo sem NENHUM
    # exame vinculado (ex.: exame apagado à parte antes desta
    # restruturação) ganha um exame novo ao salvar, auto-curando o caso.
    varios_exames_vinculados = len(modelo.exames) > 1
    exame_vinculado = modelo.exames[0] if len(modelo.exames) == 1 else None

    def _rerender_editar():
        return render_template(
            "medico/preparo_modelo_form.html", modelo=modelo,
            sugestao=_sugestao_do_formulario(request.form) if request.method == "POST" else None,
            atualizacao_pdf=request.method == "POST" and request.form.get("atualizar_pdf") == "1",
            medicamentos_catalogo=Medicamento.query.order_by(Medicamento.nome).all(),
            medicos=medicos, exame_vinculado=exame_vinculado,
            varios_exames_vinculados=varios_exames_vinculados, eh_medico_logado=eh_medico(),
            tipos_exame=_tipos_exame_ativos(),
        )

    if request.method == "POST":
        nome = request.form.get("nome", "").strip()
        if not nome:
            flash("Informe o nome do modelo.", "danger")
            return _rerender_editar()

        if _falta_especialidade_do_medico(request.form):
            flash("Informe a sua especialidade.", "danger")
            return _rerender_editar()

        # Preparo antigo (sem tipo) não é obrigado a escolher agora - só
        # não pode "escolher e depois esvaziar" um tipo que já tinha.
        tipo_exame_id, erro_tipo = _ler_tipo_exame(
            request.form, obrigatorio=modelo.tipo_exame_id is not None,
            tipo_atual_id=modelo.tipo_exame_id,
        )
        if erro_tipo:
            flash(erro_tipo, "danger")
            return _rerender_editar()

        duracao_minutos = request.form.get("duracao_minutos", type=int)
        medico_id = None
        medico_confirmado = True

        if not varios_exames_vinculados:
            # Nome também é o nome do exame (gêmeo, existente ou a criar
            # agora) - precisa continuar único entre exames, exceto contra
            # ele mesmo.
            colisao = Exame.query.filter(
                filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id), Exame.nome == nome
            )
            if exame_vinculado:
                colisao = colisao.filter(Exame.id != exame_vinculado.id)
            if colisao.first():
                flash(
                    "Já existe um exame com esse nome. Escolha um nome diferente (o mesmo nome é "
                    "usado pelo exame associado a este modelo).",
                    "danger",
                )
                return _rerender_editar()

            # Médico: se ninguém trocou a escolha no formulário, mantém o
            # que já estava (não reatribui o exame a outro médico sem
            # querer a cada edição). Só cai num provisório
            # (medico_confirmado=False) se está criando o exame agora e
            # ninguém escolheu nada ainda (ver preparo_modelos_novo).
            if eh_medico():
                medico_id = exame_vinculado.medico_id if exame_vinculado else current_user.id
            elif medicos:
                medico_id_raw = request.form.get("medico_id", "").strip()
                medico_escolhido = next((m for m in medicos if str(m.id) == medico_id_raw), None)
                if medico_escolhido:
                    medico_id = medico_escolhido.id
                elif exame_vinculado:
                    medico_id = exame_vinculado.medico_id
                    medico_confirmado = exame_vinculado.medico_confirmado
                else:
                    medico_id = medicos[0].id
                    medico_confirmado = False
            else:
                flash("Cadastre um médico na equipe antes de continuar.", "danger")
                return _rerender_editar()

        modelo.nome = nome
        modelo.tipo_exame_id = tipo_exame_id
        _registrar_sugestao_tipo(request.form, modelo)
        _atualizar_especialidade_do_medico(request.form)
        modelo.instrucoes = request.form.get("instrucoes", "").strip()
        modelo.observacoes_medicamentos = request.form.get("observacoes_medicamentos", "").strip() or None
        _salvar_cortes_e_medicamentos(modelo, request.form)

        if not varios_exames_vinculados:
            if exame_vinculado:
                exame_vinculado.nome = nome
                exame_vinculado.duracao_minutos = duracao_minutos
                exame_vinculado.medico_id = medico_id
                exame_vinculado.medico_confirmado = medico_confirmado
                exame_vinculado.associado = True
            else:
                db.session.add(Exame(
                    grupo_id=modelo.grupo_id,
                    medico_id=medico_id, nome=nome, descricao="",
                    preparo_modelo_id=modelo.id,
                    duracao_minutos=duracao_minutos,
                    medico_confirmado=medico_confirmado, associado=True,
                    criado_por_id=current_user.id,
                ))

        db.session.commit()

        erro_pdf = aplicar_pdf_original(modelo, request.form, request.files)
        if erro_pdf:
            flash(f"{erro_pdf} O restante foi salvo.", "warning")
        _gerar_paginas_se_pdf_novo(modelo)
        flash("Modelo de preparo atualizado.", "success")
        return redirect(url_for("medico.preparo_modelos_lista"))

    return _rerender_editar()


@medico_bp.route("/preparo-modelos/<int:modelo_id>/pdf-anterior/<int:anterior_id>")
@login_required
@staff_required
def preparo_modelos_pdf_anterior(modelo_id, anterior_id):
    """Baixa uma versão anterior do PDF do preparo (2026-11-06)."""
    from app.models import PreparoPdfAnterior
    from app.preparo_pdf_original import resposta_pdf_original

    modelo = PreparoModelo.query.filter(
        PreparoModelo.id == modelo_id, filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id)
    ).first_or_404()
    anterior = PreparoPdfAnterior.query.filter_by(id=anterior_id, preparo_modelo_id=modelo.id).first_or_404()
    return resposta_pdf_original(anterior, baixar=True)


@medico_bp.route("/preparo-modelos/<int:modelo_id>/remover", methods=["POST"])
@login_required
@staff_required
def preparo_modelos_remover(modelo_id):
    modelo = PreparoModelo.query.filter(
        PreparoModelo.id == modelo_id, filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id)
    ).first_or_404()
    # Mesma regra da edição: só o médico dono remove.
    if not modelo.pode_ser_editado_por(current_user):
        flash(
            f"Só {modelo.dono_medico.nome}, que criou este modelo de preparo, e os médicos associados a ele podem removê-lo.",
            "danger",
        )
        return redirect(url_for("medico.preparo_modelos_lista"))
    # Só não remove com agendamento ligado a ele (2026-10-26); exames que
    # só o usam ficam sem preparo.
    if modelo.total_agendamentos:
        flash(
            f"Esse preparo tem {modelo.total_agendamentos} agendamento(s) ligado(s) a ele - "
            "só dá para removê-lo quando não houver agendamento.",
            "danger",
        )
        return redirect(url_for("medico.preparo_modelos_lista"))
    for exame in list(modelo.exames):
        exame.preparo_modelo_id = None
    db.session.delete(modelo)
    db.session.commit()
    flash("Modelo de preparo removido.", "success")
    return redirect(url_for("medico.preparo_modelos_lista"))


@medico_bp.route("/preparo-modelos/<int:modelo_id>/pdf-original")
@login_required
@staff_required
def preparo_modelos_pdf_original(modelo_id):
    modelo = PreparoModelo.query.filter(
        PreparoModelo.id == modelo_id, filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id)
    ).first_or_404()
    if not modelo.pdf_original:
        abort(404)
    return resposta_pdf_original(modelo.pdf_original)


def _gerar_paginas_se_pdf_novo(modelo):
    """PDF recém-anexado: transforma as páginas em imagem na hora (2026-10-26,
    ver app.preparo_pdf_paginas) - é isso que o paciente vê no link do
    WhatsApp, sem IA e sem etapa de aprovação."""
    pdf = modelo.pdf_original
    if pdf is None or pdf.paginas or pdf.pagina_status == "imagens_erro":
        return False
    quantidade = gerar_paginas(pdf)
    if quantidade:
        flash(
            f"PDF anexado: as {quantidade} página(s) já aparecem para o paciente, exatamente como no seu PDF, "
            "no link do WhatsApp.", "info",
        )
        return True
    flash("O PDF foi anexado, mas não foi possível mostrar as páginas como imagem - o paciente poderá abri-lo e baixá-lo.", "warning")
    return False


@medico_bp.route("/preparo-modelos/<int:modelo_id>/pdf-original/pagina/<int:numero>.jpg")
@login_required
@staff_required
def preparo_modelos_pdf_pagina_imagem(modelo_id, numero):
    """Miniatura/visualização de uma página do PDF no formulário do modelo."""
    modelo = PreparoModelo.query.filter(
        PreparoModelo.id == modelo_id, filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id)
    ).first_or_404()
    paginas = garantir_paginas(modelo.pdf_original)
    pagina = next((p for p in paginas if p.numero == numero), None)
    if pagina is None:
        abort(404)
    return resposta_imagem_pagina(pagina)


@medico_bp.route("/preparo-modelos/pdf-importado")
@login_required
@staff_required
def preparo_modelos_pdf_importado():
    pdf = pendente_da_sessao()
    if not pdf:
        abort(404)
    return resposta_pdf_original(pdf)


def _processar_stream_de_ia_pdf(pdf_bytes):
    """Envolve `extrair_sugestao_de_pdf_com_ia_stream` persistindo um
    `ChamadaIA` (ver app.custo_ia, e o painel de custo por usuário em
    app.routes_dono) pra cada chamada que chegou a gerar custo real -
    repassa pra quem chama só os eventos "tentando"/"resultado" (os
    únicos que importam pra montar a tela de revisão), consumindo o
    evento "uso" aqui dentro.

    O sucesso/falha de cada chamada só é conhecido UM evento depois (ver
    docstring de extrair_sugestao_de_pdf_com_ia_stream) - por isso o uso
    fica "pendente" até o próximo "tentando" (senha de que o anterior
    falhou) ou "resultado" (que já diz se aquele uso foi o vencedor).

    Usado tanto pelo caminho síncrono (`_extrair_via_cadeia_de_ia`)
    quanto pelo caminho com streaming de progresso
    (`_importar_pdf_com_progresso`) - assim o registro de custo não fica
    duplicado entre os dois."""
    uso_pendente = None

    def _persistir(sucesso):
        registrar_chamada_ia(
            "importacao_pdf_preparo", uso_pendente["provedor"], uso_pendente["modelo"],
            uso_pendente["tokens_entrada"], uso_pendente["tokens_saida"],
            sucesso=sucesso, usuario_id=current_user.id,
        )
        db.session.commit()

    for evento, valor in extrair_sugestao_de_pdf_com_ia_stream(pdf_bytes):
        if evento == "tentando":
            if uso_pendente:
                _persistir(sucesso=False)
                uso_pendente = None
            yield (evento, valor)
        elif evento == "uso":
            uso_pendente = valor
        elif evento == "resultado":
            if uso_pendente:
                _persistir(sucesso=valor is not None)
                uso_pendente = None
            yield (evento, valor)


def _extrair_via_cadeia_de_ia(pdf_bytes):
    """Drena `_processar_stream_de_ia_pdf` até o fim, sem streaming de
    progresso (usado no caminho síncrono de sempre, ex.: chamada direta
    à rota sem JS/fetch, ou nos testes automatizados). Devolve
    `(sugestao, provedor_usado)` - `provedor_usado` é o nome do provedor
    que efetivamente teve sucesso (ex.: "Gemini"), ou None se nenhum
    provedor devolveu dado (quem chama cai pra extração heurística por
    regex nesse caso)."""
    ultimo_provedor_tentado = None
    sugestao = None
    for evento, valor in _processar_stream_de_ia_pdf(pdf_bytes):
        if evento == "tentando":
            ultimo_provedor_tentado = valor
        elif evento == "resultado":
            sugestao = valor
    provedor_usado = ultimo_provedor_tentado if sugestao is not None else None
    return sugestao, provedor_usado


def _renderizar_revisao_de_preparo_importado(sugestao, provedor_usado=None, modelo=None):
    """Mensagem + tela de revisão comuns aos três caminhos de importação
    de PDF (com IA via streaming de progresso, com IA sem streaming, e
    sem IA/extração local no navegador). `provedor_usado` (ex.: "Gemini")
    aparece no aviso pra quem importou saber qual IA realmente
    respondeu, já que agora existem 3 provedores possíveis na cadeia
    (ver app.ia_pdf_preparo)."""
    # (O aviso de "revise com cuidado" agora é desenhado na própria tela, com
    # o nome da IA - 2026-10-26 - em vez de uma mensagem solta no topo.)
    # Renderiza a tela de revisão direto aqui (sem redirect) em vez de
    # guardar a sugestão na sessão - o texto extraído de um PDF de preparo
    # pode ser longo o bastante para estourar o limite de 4KB do cookie de
    # sessão do Flask, o que já causou um 502 (nginx recusando "upstream
    # sent too big header" por causa do cookie gigante) em produção com um
    # PDF real. Mesma tela e mesmo contexto que o GET de
    # /preparo-modelos/novo?de_importacao=1 usaria, só que sem depender do
    # cookie para carregar o payload.
    if modelo is not None:
        # Atualização de um preparo que já existe (2026-11-06, ver
        # app.preparo_atualizacao): a revisão é a própria tela de EDITAR, com o
        # conteúdo do PDF novo no lugar do atual e o resumo do que muda.
        from app.preparo_atualizacao import resumo_mudancas

        return render_template(
            "medico/preparo_modelo_form.html", modelo=modelo, sugestao=sugestao, provedor_usado=provedor_usado,
            atualizacao_pdf=True, mudancas=resumo_mudancas(modelo, sugestao),
            medicamentos_catalogo=Medicamento.query.order_by(Medicamento.nome).all(),
            medicos=medicos_das_filiais(_filiais_da_empresa()),
            exame_vinculado=modelo.exames[0] if len(modelo.exames) == 1 else None,
            varios_exames_vinculados=len(modelo.exames) > 1, eh_medico_logado=eh_medico(),
            tipos_exame=_tipos_exame_ativos(),
        )
    return render_template(
        "medico/preparo_modelo_form.html", modelo=None, sugestao=sugestao, provedor_usado=provedor_usado,
        medicamentos_catalogo=Medicamento.query.order_by(Medicamento.nome).all(),
        medicos=medicos_das_filiais(_filiais_da_empresa()), eh_medico_logado=eh_medico(),
        tipos_exame=_tipos_exame_ativos(),
    )


def _importar_pdf_com_progresso(pdf_bytes, modelo=None):
    """Generator usado como corpo de uma resposta em streaming (ver a
    rota `preparo_modelos_importar_xlsx`, campo `mostrar_progresso_ia`) -
    emite um evento de progresso (formato "Server-Sent Events"
    simplificado, texto puro) logo antes de cada tentativa de provedor
    de IA, e por fim um evento "final" com a página de revisão já
    renderizada (ou de volta pro formulário de importação, com um flash
    de erro, se nem a IA nem a extração heurística conseguirem ler o
    PDF).

    O parseamento no navegador é feito manualmente via
    `response.body.getReader()` (ver o JS em
    medico/preparo_modelo_form.html) - não é EventSource de verdade (que
    só suporta GET), é só o mesmo formato de texto reaproveitado sobre
    uma resposta de POST comum, lido aos pedaços em vez de esperar o
    corpo inteiro."""
    ultimo_provedor_tentado = None
    sugestao = None
    for evento, valor in _processar_stream_de_ia_pdf(pdf_bytes):
        if evento == "tentando":
            ultimo_provedor_tentado = valor
            yield f"data: {json.dumps({'provedor': valor})}\n\n"
        elif evento == "resultado":
            sugestao = valor

    provedor_usado = ultimo_provedor_tentado if sugestao is not None else None

    if sugestao is None:
        try:
            sugestao = extrair_sugestao_de_pdf(io.BytesIO(pdf_bytes))
        except Exception:
            flash(
                "Não foi possível ler esse PDF. Ele pode estar corrompido, protegido por senha, ou ser "
                "uma imagem escaneada sem texto selecionável — nesse caso, cadastre o modelo manualmente.",
                "danger",
            )
            html = render_template("medico/preparo_modelo_importar_xlsx.html")
            yield f"event: final\ndata: {json.dumps({'html': html})}\n\n"
            return

    html = _renderizar_revisao_de_preparo_importado(sugestao, provedor_usado, modelo)
    yield f"event: final\ndata: {json.dumps({'html': html})}\n\n"


@medico_bp.route("/preparo-modelos/importar-xlsx", methods=["GET", "POST"])
@login_required
@staff_required
def preparo_modelos_importar_xlsx():
    """Importa um modelo de preparo a partir de um arquivo Excel (.xlsx) ou
    PDF - PDF é lido diretamente pela IA (ver app.ia_pdf_preparo) por
    padrão, com fallback automático e silencioso pra extração heurística
    por regex (app.pdf_preparo) se a IA não estiver configurada ou a
    leitura falhar por qualquer motivo. Substitui o antigo fluxo em duas
    etapas (gerar Excel a partir do PDF, revisar/ajustar no Excel,
    reimportar aqui) - agora o PDF vem direto pra tela de revisão, igual já
    acontecia com o Excel.

    Quem sobe o arquivo pode desmarcar "Usar IA" na tela (ver
    medico/preparo_modelo_form.html) para evitar o custo/instabilidade do
    Gemini - nesse caso o texto do PDF é extraído no NAVEGADOR (pdfjs, sem
    custo nenhum pro servidor) e mandado aqui pronto no campo
    `texto_extraido_cliente`; o servidor nunca chega a processar o PDF em
    si nesse caminho, só aplica a mesma extração heurística de
    app.pdf_preparo no texto recebido."""
    if request.method == "POST":
        # Importar um preparo ATUALIZADO para um modelo que já existe (vem da
        # tela de editar, campo oculto modelo_id) - mesmas regras de acesso da edição.
        modelo_atualizado = None
        if request.form.get("modelo_id", type=int):
            modelo_atualizado = PreparoModelo.query.filter(
                PreparoModelo.id == request.form.get("modelo_id", type=int),
                filtro_escopo_atual(PreparoModelo.grupo_id, PreparoModelo.criado_por_id),
            ).first_or_404()
            if not modelo_atualizado.pode_ser_editado_por(current_user):
                abort(403)
        arquivo = request.files.get("arquivo_xlsx")
        if not arquivo or not arquivo.filename:
            flash("Selecione um arquivo Excel (.xlsx) ou PDF.", "danger")
            return render_template("medico/preparo_modelo_importar_xlsx.html")

        nome_arquivo = arquivo.filename.lower()

        if nome_arquivo.endswith(".pdf"):
            # O PDF importado vira o "preparo original" que o paciente abre
            # pelo link (2026-10-24) - guardado antes de qualquer caminho,
            # porque a resposta em streaming não consegue mais gravar a sessão.
            guardar_pdf_pendente(arquivo.stream.read(), arquivo.filename)
            arquivo.stream.seek(0)
            texto_extraido_cliente = (request.form.get("texto_extraido_cliente") or "").strip()

            if texto_extraido_cliente:
                # Caminho "sem IA": o texto já veio pronto do navegador
                # (pdfjs) - nunca chama o Gemini nem sequer olha os bytes do
                # PDF, só aplica a extração heurística por regex.
                sugestao = extrair_sugestao_de_texto(texto_extraido_cliente)
                return _renderizar_revisao_de_preparo_importado(sugestao, modelo=modelo_atualizado)

            pdf_bytes = arquivo.stream.read()

            # A tela de importação (ver medico/preparo_modelo_form.html)
            # manda esse campo só quando o próprio JS está no controle da
            # submissão (fetch, não navegação normal do form) - é o que
            # permite mostrar em tempo real qual provedor de IA está sendo
            # tentado (Gemini/ChatGPT/Claude), em vez de um spinner
            # genérico parado por até ~120s. Sem esse campo (ex.: chamada
            # direta à rota, como nos testes automatizados, ou navegador
            # com JS desabilitado), cai no caminho de sempre, síncrono e
            # sem streaming.
            if request.form.get("mostrar_progresso_ia") == "1":
                return Response(
                    stream_with_context(_importar_pdf_com_progresso(pdf_bytes, modelo_atualizado)),
                    mimetype="text/event-stream",
                )

            sugestao, provedor_usado = _extrair_via_cadeia_de_ia(pdf_bytes)
            if sugestao is None:
                try:
                    sugestao = extrair_sugestao_de_pdf(io.BytesIO(pdf_bytes))
                except Exception:
                    flash(
                        "Não foi possível ler esse PDF. Ele pode estar corrompido, protegido por senha, ou ser "
                        "uma imagem escaneada sem texto selecionável — nesse caso, cadastre o modelo manualmente.",
                        "danger",
                    )
                    return render_template("medico/preparo_modelo_importar_xlsx.html")
            return _renderizar_revisao_de_preparo_importado(sugestao, provedor_usado, modelo_atualizado)

        try:
            sugestoes = extrair_sugestoes_de_xlsx(arquivo.stream)
        except Exception:
            flash(
                "Não foi possível ler essa planilha. Confira se é um arquivo .xlsx válido e se segue o "
                "formato com as colunas Tipo/Ação/Agrupador/Nome/Dias antes/Horas antes/Hora exata.",
                "danger",
            )
            return render_template("medico/preparo_modelo_importar_xlsx.html")

        if not sugestoes:
            flash("Essa planilha não tem nenhuma aba com dados.", "danger")
            return render_template("medico/preparo_modelo_importar_xlsx.html")

        if len(sugestoes) == 1:
            session["preparo_sugestao_importada"] = sugestoes[0]
            flash(
                "Dados extraídos da planilha. Revise com cuidado antes de salvar — a extração é "
                "automática e pode ter interpretado algo errado.",
                "warning",
            )
            return redirect(url_for("medico.preparo_modelos_novo", de_importacao=1))

        # Cada aba é o preparo de um exame diferente — guarda todas na
        # sessão e deixa a pessoa escolher qual importar primeiro (dá pra
        # voltar aqui depois para importar as outras abas também).
        session["preparo_xlsx_sugestoes"] = sugestoes
        return redirect(url_for("medico.preparo_modelos_importar_xlsx_escolher"))

    return render_template("medico/preparo_modelo_importar_xlsx.html")


@medico_bp.route("/preparo-modelos/importar-xlsx/escolher", methods=["GET", "POST"])
@login_required
@staff_required
def preparo_modelos_importar_xlsx_escolher():
    sugestoes = session.get("preparo_xlsx_sugestoes")
    if not sugestoes:
        flash("Nenhuma planilha importada ainda — envie o arquivo primeiro.", "danger")
        return redirect(url_for("medico.preparo_modelos_importar_xlsx"))

    if request.method == "POST":
        indice = request.form.get("indice", type=int)
        if indice is None or not (0 <= indice < len(sugestoes)):
            flash("Selecione uma aba válida.", "danger")
            return redirect(url_for("medico.preparo_modelos_importar_xlsx_escolher"))

        session["preparo_sugestao_importada"] = sugestoes[indice]
        flash(
            "Dados extraídos da planilha. Revise com cuidado antes de salvar — a extração é automática "
            "e pode ter interpretado algo errado.",
            "warning",
        )
        return redirect(url_for("medico.preparo_modelos_novo", de_importacao=1))

    return render_template("medico/preparo_modelo_importar_xlsx_escolher.html", sugestoes=sugestoes)


# ---------- Agenda ----------

@medico_bp.route("/agenda")
@login_required
@staff_required
def agenda():
    # A tela de agenda foi incorporada ao painel (não existe mais um item
    # de menu separado) — este redirecionamento mantém funcionando os
    # links/botões antigos que ainda apontam para cá.
    return redirect(url_for("medico.dashboard", _anchor="agenda-completa"))


def _agendamento_em_conflito(medico_id, inicio, duracao_minutos, ignorar_id=None):
    """Outro agendamento do MESMO médico que se sobrepõe a este horário
    (pedido do Silvan, 2026-10-21: deixava marcar dois exames do mesmo
    médico no mesmo dia e hora). Cada exame ocupa da hora marcada até
    hora + duração do exame; sem duração cadastrada, só a hora exata.
    Vale em qualquer grupo: é a agenda da pessoa."""
    fim = inicio + timedelta(minutes=duracao_minutos or 0)
    candidatos = Agendamento.query.filter(
        Agendamento.medico_id == medico_id,
        Agendamento.data_hora >= inicio - timedelta(days=1),
        Agendamento.data_hora <= fim + timedelta(days=1),
    ).all()
    for outro in candidatos:
        if ignorar_id and outro.id == ignorar_id:
            continue
        outro_fim = outro.data_hora + timedelta(minutes=(outro.exame.duracao_minutos if outro.exame else 0) or 0)
        mesmo_inicio = outro.data_hora == inicio
        sobrepoe = outro.data_hora < fim and inicio < outro_fim
        if mesmo_inicio or sobrepoe:
            return outro
    return None


def _mensagem_conflito(conflito, inicio, duracao_minutos):
    """Texto do aviso de conflito de horário. Se o choque é pela duração
    (não no mesmo horário), diz isso e mostra a previsão de término
    (pedido do Silvan, 2026-10-21)."""
    medico = conflito.medico.nome if conflito.medico else "O médico"
    outro = f"{conflito.exame.nome if conflito.exame else 'exame'} com {conflito.paciente.nome}"
    if conflito.data_hora == inicio:
        return (
            f"{medico} já tem um exame nesse horário: {outro}, em "
            f"{conflito.data_hora.strftime('%d/%m/%Y às %H:%M')}. Escolha outro horário."
        )
    duracao_outro = (conflito.exame.duracao_minutos if conflito.exame else 0) or 0
    outro_fim = conflito.data_hora + timedelta(minutes=duracao_outro)
    partes = [f"Não é possível marcar em {inicio.strftime('%d/%m/%Y às %H:%M')} por causa da duração dos exames."]
    if duracao_outro:
        partes.append(
            f"{medico} tem {outro} às {conflito.data_hora.strftime('%H:%M')}, com duração de {duracao_outro} min "
            f"(previsão de término às {outro_fim.strftime('%H:%M')})."
        )
    else:
        partes.append(f"{medico} tem {outro} às {conflito.data_hora.strftime('%H:%M')}.")
    if duracao_minutos:
        fim = inicio + timedelta(minutes=duracao_minutos)
        partes.append(f"Este exame dura {duracao_minutos} min (previsão de término às {fim.strftime('%H:%M')}).")
    if inicio > conflito.data_hora:
        partes.append(f"Escolha um horário a partir das {outro_fim.strftime('%H:%M')}.")
    else:
        limite = conflito.data_hora - timedelta(minutes=duracao_minutos or 0)
        partes.append(
            f"Escolha um horário até as {limite.strftime('%H:%M')} ou a partir das {outro_fim.strftime('%H:%M')}."
        )
    return " ".join(partes)


def _contexto_agendamento():
    """Pacientes, exames e médicos que a janela "Agendar exame" oferece ao usuário
    atual (mesmo escopo de medico_agenda_pessoal) + a filial atual."""
    filial = clinica_atual()
    pacientes = Paciente.query.filter(_filtro_pacientes_da_empresa()).all()
    exames_query = Exame.query.filter(_filtro_exame_por_filial(filial), Exame.associado.is_(True))
    if eh_medico():
        exames_query = exames_query.filter(
            or_(Exame.medico_id == current_user.id, Exame.medicos_extra.any(id=current_user.id))
        )
    medicos = [] if eh_medico() else _medicos_do_escopo_atual(filial)
    return pacientes, exames_query.all(), medicos, filial


@medico_bp.route("/agenda/novo/print", methods=["POST"])
@login_required
@staff_required
def agenda_novo_print():
    """Lê um print da agenda de outro sistema e devolve os agendamentos lidos,
    já casados com os pacientes/exames/médicos do MedIA, para PREENCHER a janela
    "Agendar exame" (nada é gravado; a imagem não é guardada). Ver app.ia_print_agenda."""
    from app.ia_print_agenda import PROMPT, SISTEMA, casar_agendamento
    from app.ia_print_paciente import MAX_BYTES, ler_json_do_print, tipo_da_imagem

    arquivo = request.files.get("imagem")
    conteudo = arquivo.stream.read(MAX_BYTES + 1) if arquivo else b""
    if not conteudo:
        return jsonify({"ok": False, "erro": "Nenhuma imagem recebida."}), 400
    if len(conteudo) > MAX_BYTES:
        return jsonify({"ok": False, "erro": "Imagem grande demais (máximo 6 MB)."}), 400
    mime = tipo_da_imagem(conteudo)
    if not mime:
        return jsonify({"ok": False, "erro": "Use uma imagem PNG, JPEG ou WebP."}), 400

    resultado, usos = ler_json_do_print(conteudo, mime, PROMPT, SISTEMA, chave="agendamentos", normalizar=lambda b: b, ponto="print_agenda")
    for uso in usos:
        registrar_chamada_ia("print_agenda", uso["provedor"], uso["modelo"], uso["entrada"], uso["saida"],
                             resultado["ok"], usuario_id=current_user.id)
    db.session.commit()
    if not resultado["ok"]:
        return jsonify({"ok": False, "erro": resultado["erro"]}), 502
    lidos = resultado["itens"]
    if not lidos:
        return jsonify({"ok": False, "erro": "Não encontrei agendamentos nesse print." + (
            f" ({resultado['observacao']})" if resultado["observacao"] else "")})

    pacientes, exames, medicos, _filial = _contexto_agendamento()
    agendamentos = [casar_agendamento(b, pacientes, exames, medicos) for b in lidos[:30]]
    return jsonify({"ok": True, "agendamentos": agendamentos})


# ---------- Importar vários agendamentos (planilha ou print de agenda) ----------

MAX_AGENDAMENTOS_PRINT = 40


def _validar_linhas_agendamentos(linhas):
    """Confere cada linha ({paciente, cpf, exame, data, hora, medico, observacoes}) com as
    regras do "Agendar exame" individual e devolve campos já casados com o cadastro
    (texto exato) + `problema` (None se pode ser importada) + `aviso`. Regra fixa, sem IA."""
    from app.ia_print_agenda import casar_agendamento

    pacientes, exames, medicos, _filial = _contexto_agendamento()
    por_pac = {p.id: p for p in pacientes}
    por_exame = {e.id: e for e in exames}
    por_medico = {m.id: m for m in medicos}
    agora = agora_brasilia().replace(tzinfo=None)
    ocupados, saida = [], []  # ocupados: (medico_id, inicio, fim, linha) já aceitos nesta lista
    for n, l in enumerate(linhas):
        c = casar_agendamento({"paciente": l.get("paciente"), "cpf": l.get("cpf"), "exame": l.get("exame"),
                               "data": l.get("data"), "hora": l.get("hora"), "medico": l.get("medico")},
                              pacientes, exames, medicos)
        pac = por_pac.get(int(c["paciente_id"])) if c["paciente_id"] else None
        exame = por_exame.get(int(c["exame_id"])) if c["exame_id"] else None
        inicio = datetime.strptime(c["data_hora"], "%Y-%m-%dT%H:%M") if c["data_hora"] else None
        problema, aviso = None, None
        medico_id = int(c["medico_id"]) if c["medico_id"] else None
        if eh_medico():
            medico_id = current_user.id
        elif exame and not medico_id:
            candidatos = [m for m in medicos if exame.medico_pode_atender(m.id)]
            if len(candidatos) == 1:
                medico_id = candidatos[0].id
        if not pac or not exame or not inicio:
            problema = " ".join(a for a in c["avisos"] if not a.startswith("Na lista está") and not a.startswith("Médico"))
            if not problema:
                problema = "Confira paciente, exame, data e hora."
        else:
            aviso = next((a for a in c["avisos"] if a.startswith("Na lista está")), None)
            if inicio < agora:
                problema = "A data/hora já passou."
            elif not medico_id:
                problema = "Escolha o médico que atende este exame."
            elif not exame.medico_pode_atender(medico_id):
                problema = "Este médico não atende esse exame."
            else:
                conflito = _agendamento_em_conflito(medico_id, inicio, exame.duracao_minutos)
                if conflito:
                    problema = _mensagem_conflito(conflito, inicio, exame.duracao_minutos)
                else:
                    fim = inicio + timedelta(minutes=exame.duracao_minutos or 0)
                    for m_id, i0, f0, ln in ocupados:
                        if m_id == medico_id and (i0 == inicio or (i0 < fim and inicio < f0)):
                            problema = f"Conflita com a linha {ln} desta lista (mesmo médico e horário)."
                            break
                    else:
                        ocupados.append((medico_id, inicio, fim, n + 1))
        saida.append({
            "paciente": pac.nome if pac else (l.get("paciente") or "").strip(), "cpf": (l.get("cpf") or "").strip(),
            "exame": exame.nome if exame else (l.get("exame") or "").strip(),
            "medico_id": medico_id if (medico_id and not eh_medico()) else "",
            "data": inicio.strftime("%d/%m/%Y") if inicio else (l.get("data") or "").strip(),
            "hora": inicio.strftime("%H:%M") if inicio else (l.get("hora") or "").strip(),
            "observacoes": (l.get("observacoes") or "").strip(), "problema": problema, "aviso": aviso,
            "_paciente": pac, "_exame": exame, "_medico_id": medico_id, "_inicio": inicio,
        })
    return saida


def _tela_conferir_agendamentos(linhas, origem, mensagem=None):
    itens = _validar_linhas_agendamentos(linhas)
    _p, exames, medicos, _f = _contexto_agendamento()
    return render_template("medico/agendamentos_importar_conferir.html", itens=itens, origem=origem, mensagem=mensagem,
                           exames=exames, medicos=medicos, validos=sum(1 for i in itens if not i["problema"]))


@medico_bp.route("/agenda/importar/modelo")
@login_required
@staff_required
def agendamentos_importar_modelo():
    from app.agendamentos_importacao import modelo_xlsx

    return send_file(io.BytesIO(modelo_xlsx()), as_attachment=True, download_name="modelo_agendamentos.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@medico_bp.route("/agenda/importar/planilha", methods=["POST"])
@login_required
@staff_required
def agendamentos_importar_planilha():
    """Passo 1: lê a planilha e mostra a conferência (nada é gravado)."""
    from app.agendamentos_importacao import ErroImportacao, ler_planilha

    arquivo = request.files.get("arquivo")
    if not arquivo or not arquivo.filename:
        flash("Selecione a planilha (.xlsx ou .csv).", "danger")
        return redirect(url_for("medico.medico_agenda_pessoal"))
    try:
        linhas = ler_planilha(arquivo.stream.read(), arquivo.filename)
    except ErroImportacao as erro:
        flash(str(erro), "danger")
        return redirect(url_for("medico.medico_agenda_pessoal"))
    return _tela_conferir_agendamentos(linhas, "planilha")


@medico_bp.route("/agenda/importar/print", methods=["POST"])
@login_required
@staff_required
def agendamentos_importar_print():
    """Passo 1 (por print): a IA lê os agendamentos do print da agenda e mostra a conferência
    (nada é gravado; a imagem não é guardada). Ver app.ia_print_agenda."""
    from app.ia_print_agenda import PROMPT, SISTEMA
    from app.ia_print_paciente import MAX_BYTES, ler_json_do_print, tipo_da_imagem

    arquivo = request.files.get("imagem")
    conteudo = arquivo.stream.read(MAX_BYTES + 1) if arquivo else b""
    mime = tipo_da_imagem(conteudo) if conteudo else None
    if not conteudo or len(conteudo) > MAX_BYTES or not mime:
        flash("Envie uma imagem PNG, JPEG ou WebP de até 6 MB.", "danger")
        return redirect(url_for("medico.medico_agenda_pessoal"))
    resultado, usos = ler_json_do_print(conteudo, mime, PROMPT, SISTEMA, chave="agendamentos",
                                        normalizar=lambda b: b, ponto="print_agenda")
    for uso in usos:
        registrar_chamada_ia("print_agenda", uso["provedor"], uso["modelo"], uso["entrada"], uso["saida"],
                             resultado["ok"], usuario_id=current_user.id)
    db.session.commit()
    if not resultado["ok"]:
        flash(resultado["erro"], "danger")
        return redirect(url_for("medico.medico_agenda_pessoal"))
    lidos = resultado["itens"]
    if not lidos:
        flash("Não encontrei agendamentos nesse print." + (f" ({resultado['observacao']})" if resultado["observacao"] else ""), "warning")
        return redirect(url_for("medico.medico_agenda_pessoal"))
    aviso = None
    if len(lidos) > MAX_AGENDAMENTOS_PRINT:
        aviso = (f"O print tem {len(lidos)} agendamentos; trouxe os {MAX_AGENDAMENTOS_PRINT} primeiros. Para listas grandes, "
                 "use a planilha (mais segura que a leitura de imagem).")
        lidos = lidos[:MAX_AGENDAMENTOS_PRINT]
    linhas = [{"paciente": b.get("paciente"), "cpf": b.get("cpf"), "exame": b.get("exame"), "data": b.get("data"),
               "hora": b.get("hora"), "medico": b.get("medico"), "observacoes": ""} for b in lidos]
    return _tela_conferir_agendamentos(linhas, "print", aviso)


@medico_bp.route("/agenda/importar/confirmar", methods=["POST"])
@login_required
@staff_required
def agendamentos_importar_confirmar():
    """Passo 2: revalida as linhas marcadas (podem ter sido corrigidas na tela) e grava as
    válidas. As que ainda têm problema voltam para correção. Não manda o aviso de
    "agendamento criado" por WhatsApp aos pacientes."""
    marcados = [i for i in request.form.getlist("marcar") if i.isdigit()][:600]
    nomes = ("paciente", "cpf", "exame", "data", "hora", "observacoes")
    linhas = []
    for i in marcados:
        l = {n: request.form.get(f"{n}_{i}", "") for n in nomes}
        medico_id = request.form.get(f"medico_{i}", type=int)
        l["medico"] = ""
        l["_medico_id"] = medico_id
        linhas.append(l)
    if not linhas:
        flash("Nenhum agendamento marcado para importar.", "warning")
        return redirect(url_for("medico.medico_agenda_pessoal"))
    # O médico escolhido na tela vira o nome exato para o mesmo casamento da leitura.
    _p, _e, medicos, filial = _contexto_agendamento()
    por_id = {m.id: m for m in medicos}
    for l in linhas:
        if l["_medico_id"] in por_id:
            l["medico"] = por_id[l["_medico_id"]].nome
    itens = _validar_linhas_agendamentos(linhas)
    gravados, restantes = 0, []
    for i, l in zip(itens, linhas):
        if i["problema"]:
            restantes.append(l)
            continue
        db.session.add(Agendamento(
            grupo_id=filial.id if filial else None,
            criado_por_id=current_user.id if not filial else None,
            paciente_id=i["_paciente"].id, exame_id=i["_exame"].id, medico_id=i["_medico_id"],
            data_hora=i["_inicio"], observacoes=i["observacoes"],
        ))
        db.session.flush()
        gravados += 1
    db.session.commit()
    if not restantes:
        flash(f"{gravados} agendamento(s) importado(s). Nenhum aviso foi enviado aos pacientes pelo WhatsApp.", "success")
        return redirect(url_for("medico.medico_agenda_pessoal"))
    return _tela_conferir_agendamentos(restantes, "correcao", f"{gravados} agendamento(s) importado(s). Os abaixo precisam de correção.")


@medico_bp.route("/agenda/novo", methods=["GET", "POST"])
@login_required
@staff_required
def agenda_novo():
    filiais_disponiveis = filiais_atuais()

    if request.method == "POST":
        def _voltar(destino_antigo):
            """Veio da janela "Agendar exame" (tela única de exames
            agendados, pedido do Silvan 2026-10-21)? Volta para ela com a
            janela aberta e os campos preenchidos; senão, para o
            formulário de página inteira, como antes."""
            if request.form.get("origem") == "agenda":
                session["agendar_form"] = {
                    c: request.form.get(c, "")
                    for c in ("paciente_id", "exame_id", "medico_id", "data_hora", "observacoes")
                }
                return redirect(url_for("medico.medico_agenda_pessoal", agendar=1))
            return redirect(destino_antigo)

        filial_id = request.form.get("filial_id", type=int)
        paciente_id = request.form.get("paciente_id", type=int)
        exame_id = request.form.get("exame_id", type=int)
        data_hora_str = request.form.get("data_hora")
        observacoes = request.form.get("observacoes", "").strip()

        # Fatia 6: sem Grupo (conta solo), `filiais_disponiveis` é vazia -
        # não há filial pra escolher, e não é mais um erro (era antes).
        filial = next((f for f in filiais_disponiveis if f.id == filial_id), None)
        if filiais_disponiveis and not filial:
            flash("Escolha uma filial válida.", "danger")
            return _voltar(url_for("medico.agenda_novo"))

        if not paciente_id or not exame_id:
            flash("Escolha um paciente e um exame válidos.", "danger")
            return _voltar(url_for("medico.agenda_novo", filial_id=filial.id if filial else None))

        # O médico só pode agendar para os seus próprios exames (principal
        # ou associado). Quando o exame tem mais de um médico associado,
        # é o médico escolhido no formulário (medico_id) que efetivamente
        # atende esse agendamento — não necessariamente o médico principal
        # do exame.
        medico_id_form = request.form.get("medico_id", type=int)

        # O exame precisa pertencer à filial escolhida; o paciente é da
        # EMPRESA (qualquer paciente da empresa pode ser agendado em
        # qualquer filial - a filial do atendimento é a deste agendamento).
        paciente = Paciente.query.filter(Paciente.id == paciente_id, _filtro_pacientes_da_empresa()).first()
        # Só exame ASSOCIADO à filial pode ser agendado (item de catálogo
        # sem associação não é ofertado em lugar nenhum).
        exame_query = Exame.query.filter(_filtro_exame_por_filial(filial), Exame.id == exame_id, Exame.associado.is_(True))
        if eh_medico():
            exame_query = exame_query.filter(
                or_(Exame.medico_id == current_user.id, Exame.medicos_extra.any(id=current_user.id))
            )
        elif medico_id_form:
            exame_query = exame_query.filter(
                or_(Exame.medico_id == medico_id_form, Exame.medicos_extra.any(id=medico_id_form))
            )
        exame = exame_query.first()
        if not paciente or not exame:
            flash("Paciente ou exame inválido para a filial/médico escolhidos.", "danger")
            return _voltar(url_for("medico.agenda_novo", filial_id=filial.id if filial else None, medico_id=medico_id_form))

        if eh_medico():
            medico_atende_id = current_user.id
        elif medico_id_form and exame.medico_pode_atender(medico_id_form):
            medico_atende_id = medico_id_form
        else:
            medico_atende_id = exame.medico_id

        try:
            data_hora = datetime.strptime(data_hora_str, "%Y-%m-%dT%H:%M")
        except (ValueError, TypeError):
            flash("Data/hora inválida.", "danger")
            return _voltar(url_for("medico.agenda_novo", filial_id=filial.id if filial else None, medico_id=medico_id_form))

        conflito = _agendamento_em_conflito(medico_atende_id, data_hora, exame.duracao_minutos)
        if conflito:
            flash(_mensagem_conflito(conflito, data_hora, exame.duracao_minutos), "danger")
            return _voltar(url_for("medico.agenda_novo", filial_id=filial.id if filial else None, medico_id=medico_id_form))

        agendamento = Agendamento(
            grupo_id=filial.id if filial else None,
            # Fatia 6: sem Grupo (conta solo), o agendamento fica escopado
            # pelo dono pessoal (ver clinica_utils.filtro_escopo_atual()).
            criado_por_id=current_user.id if not filial else None,
            paciente_id=paciente.id,
            exame_id=exame.id,
            medico_id=medico_atende_id,
            data_hora=data_hora,
            observacoes=observacoes,
        )
        db.session.add(agendamento)
        db.session.commit()
        # Pedido do Silvan (2026-09-10): avisar o paciente no WhatsApp que
        # o agendamento foi criado (data/hora + lembrete de que aquele
        # número é o canal para dúvidas sobre o preparo) - só na CRIAÇÃO
        # inicial (não em edição/reagendamento), e só aqui, que é o único
        # lugar do sistema onde um agendamento REAL é criado (ver
        # enviar_agendamento_criado_whatsapp em app/whatsapp_envio.py;
        # nunca chamada para o agendamento sintético de
        # _garantir_agendamento_teste, usado só por "Testar IA").
        enviar_agendamento_criado_whatsapp(agendamento)
        flash("Agendamento criado com sucesso.", "success")
        if request.form.get("origem") == "agenda":
            return redirect(url_for("medico.medico_agenda_pessoal"))
        return redirect(url_for("medico.agenda"))

    # GET — monta os campos dependentes (filial -> médico -> exame/paciente)
    # a partir da query string, pra permitir trocar filial/médico sem perder
    # o restante do formulário (feito via um pequeno reload no template).
    filial_id_param = request.args.get("filial_id", type=int)
    filial_selecionada = (
        next((f for f in filiais_disponiveis if f.id == filial_id_param), None)
        or clinica_atual()
    )

    if eh_medico():
        medicos_disponiveis = []
        medico_selecionado_id = current_user.id
    else:
        medicos_disponiveis = _medicos_do_escopo_atual(filial_selecionada)
        medico_id_param = request.args.get("medico_id", type=int)
        medico_selecionado_id = medico_id_param if any(m.id == medico_id_param for m in medicos_disponiveis) else None
        if medico_selecionado_id is None and len(medicos_disponiveis) == 1:
            medico_selecionado_id = medicos_disponiveis[0].id

    # Pacientes são da EMPRESA - a lista não depende da filial escolhida
    # (a filial vale só para o exame e para onde o atendimento acontece).
    pacientes = Paciente.query.filter(_filtro_pacientes_da_empresa()).order_by(Paciente.nome).all()

    exames_query = Exame.query.filter(_filtro_exame_por_filial(filial_selecionada), Exame.associado.is_(True))
    if eh_medico():
        exames_query = exames_query.filter(
            or_(Exame.medico_id == current_user.id, Exame.medicos_extra.any(id=current_user.id))
        )
    elif medico_selecionado_id:
        exames_query = exames_query.filter(
            or_(Exame.medico_id == medico_selecionado_id, Exame.medicos_extra.any(id=medico_selecionado_id))
        )
    exames = exames_query.order_by(Exame.nome).all()

    return render_template(
        "medico/agenda_form.html",
        pacientes=pacientes,
        exames=exames,
        filiais_disponiveis=filiais_disponiveis,
        filial_selecionada=filial_selecionada,
        medicos_disponiveis=medicos_disponiveis,
        medico_selecionado_id=medico_selecionado_id,
        eh_medico=eh_medico(),
    )


def _resolver_medico_alvo(filiais, medico_id):
    """Mesma regra usada em toda tela "do médico": um médico sem
    perm_equipe só vê/edita os próprios dados; secretárias e médicos com
    perm_equipe podem escolher qualquer médico dos locais em que a pessoa
    atua. Retorna (pode_escolher_medico, medico_alvo) — medico_alvo é None
    só quando não há nenhum médico cadastrado (caso em que o chamador deve
    redirecionar)."""
    pode_escolher_medico = current_user.perm_equipe or not eh_medico()
    if pode_escolher_medico:
        medicos = medicos_das_filiais(filiais)
        medico_alvo = next((m for m in medicos if m.id == medico_id), None)
        if not medico_alvo:
            medico_alvo = current_user if eh_medico() else (medicos[0] if medicos else None)
    else:
        medico_alvo = current_user
    return pode_escolher_medico, medico_alvo


# ---------- Meus exames agendados (agenda pessoal do médico) ----------

@medico_bp.route("/medico-agenda", methods=["GET"])
@medico_bp.route("/medico-agenda/<int:medico_id>", methods=["GET"])
@login_required
@staff_required
def medico_agenda_pessoal(medico_id=None):
    """Tela única de exames agendados (pedido do Silvan, 2026-10-21): lista
    e "Agendar exame" numa janela - o item de menu "Agendar exame" saiu.
    Médico vê só os exames dele; secretária vê os de todos os médicos do
    grupo, com filtro opcional por médico (`medico_id`)."""
    filiais = filiais_atuais()
    filial = clinica_atual()
    consulta = Agendamento.query.filter(filtro_escopo_atual(Agendamento.grupo_id, Agendamento.criado_por_id))
    medicos = []
    medico_filtro = None
    if eh_medico():
        consulta = consulta.filter(Agendamento.medico_id == current_user.id)
    else:
        medicos = medicos_das_filiais(filiais)
        medico_filtro = next((m for m in medicos if m.id == medico_id), None)
        if medico_filtro:
            consulta = consulta.filter(Agendamento.medico_id == medico_filtro.id)

    # Lista de trabalho — sem filtro de status nem de data: um exame de
    # hoje que já passou do horário mas ainda não foi encerrado continua
    # precisando aparecer aqui.
    proximos = consulta.order_by(Agendamento.data_hora.asc()).all()

    # Dados da janela "Agendar exame" (o POST vai para medico.agenda_novo).
    pacientes = Paciente.query.filter(_filtro_pacientes_da_empresa()).order_by(Paciente.nome).all()
    exames_query = Exame.query.filter(_filtro_exame_por_filial(filial), Exame.associado.is_(True))
    if eh_medico():
        exames_query = exames_query.filter(
            or_(Exame.medico_id == current_user.id, Exame.medicos_extra.any(id=current_user.id))
        )
    exames = exames_query.order_by(Exame.nome).all()
    medicos_agendar = [] if eh_medico() else _medicos_do_escopo_atual(filial)
    agendar_form = session.pop("agendar_form", None) if request.args.get("agendar") else None
    remarcar_erro = session.pop("remarcar_erro", None) if request.args.get("remarcar") else None
    return render_template(
        "medico/medico_agenda_pessoal.html",
        proximos=proximos,
        medicos=medicos,
        medico_filtro=medico_filtro,
        eh_medico=eh_medico(),
        filial=filial,
        pacientes=pacientes,
        exames=exames,
        medicos_agendar=medicos_agendar,
        agendar_form=agendar_form,
        abrir_agendar=bool(request.args.get("agendar")),
        remarcar_erro=remarcar_erro,
        timedelta=timedelta,
    )


@medico_bp.route("/minha-agenda-completa")
@login_required
@staff_required
def minha_agenda_completa():
    """Agenda CONSOLIDADA do médico logado: os agendamentos dele em TODOS
    os locais em que atende - inclusive filiais de outras empresas. As
    empresas não se enxergam entre si, mas a agenda do médico é uma só:
    esta tela é a visão dessa agenda única, um dos ganhos do médico
    multi-clínica por código mestre. Só a própria pessoa logada vê a
    consolidação - a secretária de cada clínica continua vendo apenas a
    agenda da clínica dela."""
    if not eh_medico():
        flash("Esta tela é a agenda pessoal consolidada de contas de médico.", "danger")
        return redirect(url_for("medico.dashboard"))
    agendamentos = (
        Agendamento.query.filter(
            Agendamento.medico_id == current_user.id,
            Agendamento.data_hora >= datetime.utcnow() - timedelta(days=1),
        )
        .order_by(Agendamento.data_hora.asc())
        .all()
    )
    return render_template("medico/minha_agenda_completa.html", agendamentos=agendamentos)


# ---------- Atendimento (continuidade/encerramento da consulta) ----------

@medico_bp.route("/agenda/<int:agendamento_id>/atendimento", methods=["GET", "POST"])
@login_required
@staff_required
def atendimento(agendamento_id):
    query = Agendamento.query.filter(
        Agendamento.id == agendamento_id,
        filtro_escopo_atual(Agendamento.grupo_id, Agendamento.criado_por_id),
    )
    if eh_medico():
        query = query.filter(Agendamento.medico_id == current_user.id)
    agendamento = query.first_or_404()

    if request.method == "POST":
        agendamento.notas_atendimento = request.form.get("notas_atendimento", "").strip() or None
        if request.form.get("encerrar") == "on":
            agendamento.encerrado_em = datetime.utcnow()
            flash("Atendimento encerrado.", "success")
        else:
            flash("Observações da consulta salvas.", "success")
        db.session.commit()
        return redirect(url_for("medico.atendimento", agendamento_id=agendamento.id))

    # Perguntas que o paciente fez pelo app sobre este exame — pra o
    # médico já chegar na consulta sabendo o que foi perguntado. Prioriza
    # o vínculo direto com este agendamento (ChatMensagem.agendamento_id);
    # o "or" com o filtro antigo por exame é só pra perguntas feitas antes
    # desse vínculo existir, que ficaram sem agendamento_id preenchido.
    mensagens_chat = (
        ChatMensagem.query.filter(
            ChatMensagem.paciente_id == agendamento.paciente_id,
            or_(
                ChatMensagem.agendamento_id == agendamento.id,
                and_(ChatMensagem.agendamento_id.is_(None), ChatMensagem.exame_id == agendamento.exame_id),
            ),
        )
        .order_by(ChatMensagem.criado_em.desc())
        .all()
    )
    # Notas de atendimentos anteriores do mesmo paciente (com qualquer
    # médico/exame) — reaproveitáveis como histórico de referência. Cada
    # um vira seu próprio expand panel na tela, mostrando ao abrir as
    # perguntas feitas especificamente para aquela consulta.
    atendimentos_anteriores_raw = (
        Agendamento.query.filter(
            Agendamento.paciente_id == agendamento.paciente_id,
            Agendamento.id != agendamento.id,
            Agendamento.notas_atendimento.isnot(None),
        )
        .order_by(Agendamento.data_hora.desc())
        .limit(10)
        .all()
    )
    atendimentos_anteriores = []
    for a in atendimentos_anteriores_raw:
        mensagens_da_consulta = (
            ChatMensagem.query.filter(
                ChatMensagem.paciente_id == agendamento.paciente_id,
                or_(
                    ChatMensagem.agendamento_id == a.id,
                    # Fallback para perguntas de antes do vínculo direto
                    # existir: aproxima pela data (mesmo exame, feitas até
                    # o dia daquela consulta).
                    and_(
                        ChatMensagem.agendamento_id.is_(None),
                        ChatMensagem.exame_id == a.exame_id,
                        ChatMensagem.criado_em <= a.data_hora,
                    ),
                ),
            )
            .order_by(ChatMensagem.criado_em.desc())
            .all()
        )
        atendimentos_anteriores.append((a, mensagens_da_consulta))

    return render_template(
        "medico/atendimento.html",
        agendamento=agendamento,
        mensagens_chat=mensagens_chat,
        atendimentos_anteriores=atendimentos_anteriores,
    )


@medico_bp.route("/agenda/<int:agendamento_id>/encerrar-rapido", methods=["POST"])
@login_required
@staff_required
def atendimento_encerrar_rapido(agendamento_id):
    """Encerra o agendamento com um único clique, sem abrir a tela de
    atendimento nem exigir nenhuma observação (pedido do Silvan,
    2026-09-25, pra quando não há nada a anotar). Propositalmente NÃO
    toca em `notas_atendimento` - só a rota `atendimento` (acima) escreve
    nesse campo, pra nunca zerar uma nota já existente."""
    query = Agendamento.query.filter(
        Agendamento.id == agendamento_id,
        filtro_escopo_atual(Agendamento.grupo_id, Agendamento.criado_por_id),
    )
    if eh_medico():
        query = query.filter(Agendamento.medico_id == current_user.id)
    agendamento = query.first_or_404()

    if not agendamento.encerrado_em:
        agendamento.encerrado_em = datetime.utcnow()
        db.session.commit()
        flash("Atendimento encerrado.", "success")

    return redirect(request.referrer or url_for("medico.medico_agenda_pessoal"))


def _agendamento_do_escopo_ou_404(agendamento_id):
    """Agendamento do grupo atual; médico só mexe nos dele (mesma regra de
    atendimento_encerrar_rapido)."""
    query = Agendamento.query.filter(
        Agendamento.id == agendamento_id,
        filtro_escopo_atual(Agendamento.grupo_id, Agendamento.criado_por_id),
    )
    if eh_medico():
        query = query.filter(Agendamento.medico_id == current_user.id)
    return query.first_or_404()


@medico_bp.route("/agenda/<int:agendamento_id>/cancelar", methods=["POST"])
@login_required
@staff_required
def agenda_cancelar(agendamento_id):
    """Cancela (apaga) um agendamento - pelo calendário de exames agendados
    (pedido do Silvan, 2026-10-21). Não cancela exame já encerrado nem com
    resultado anexado. As conversas do paciente ficam (só perdem o vínculo
    com este agendamento)."""
    agendamento = _agendamento_do_escopo_ou_404(agendamento_id)
    if agendamento.encerrado_em:
        flash("Este atendimento já foi encerrado - não dá para cancelar.", "danger")
        return redirect(url_for("medico.medico_agenda_pessoal"))
    if ResultadoExame.query.filter_by(agendamento_id=agendamento.id).first():
        flash("Este exame já tem resultado anexado - não dá para cancelar.", "danger")
        return redirect(url_for("medico.medico_agenda_pessoal"))
    descricao = (
        f"{agendamento.exame.nome if agendamento.exame else 'Exame'} de {agendamento.paciente.nome} "
        f"em {agendamento.data_hora.strftime('%d/%m/%Y às %H:%M')}"
    )
    ChatMensagem.query.filter_by(agendamento_id=agendamento.id).update({"agendamento_id": None})
    ConversaWhatsapp.query.filter_by(agendamento_id=agendamento.id).update({"agendamento_id": None})
    db.session.delete(agendamento)
    db.session.commit()
    flash(f"Agendamento cancelado: {descricao}.", "success")
    return redirect(url_for("medico.medico_agenda_pessoal"))


@medico_bp.route("/agenda/<int:agendamento_id>/remarcar", methods=["POST"])
@login_required
@staff_required
def agenda_remarcar(agendamento_id):
    """Muda a data e a hora de um agendamento (pedido do Silvan,
    2026-10-21), com a mesma checagem de conflito do agendar."""
    agendamento = _agendamento_do_escopo_ou_404(agendamento_id)
    if agendamento.encerrado_em:
        flash("Este atendimento já foi encerrado - não dá para remarcar.", "danger")
        return redirect(url_for("medico.medico_agenda_pessoal"))

    def _voltar_com_erro(mensagem):
        """Reabre a janela do exame com o aviso dentro dela e a data
        tentada (pedido do Silvan, 2026-10-21 - antes a janela fechava e o
        aviso ia para o topo da tela)."""
        session["remarcar_erro"] = {
            "id": agendamento.id, "mensagem": mensagem, "data_hora": request.form.get("data_hora", ""),
        }
        return redirect(url_for("medico.medico_agenda_pessoal", remarcar=agendamento.id))

    try:
        nova = datetime.strptime(request.form.get("data_hora", ""), "%Y-%m-%dT%H:%M")
    except ValueError:
        return _voltar_com_erro("Data/hora inválida.")
    duracao = agendamento.exame.duracao_minutos if agendamento.exame else None
    conflito = _agendamento_em_conflito(agendamento.medico_id, nova, duracao, ignorar_id=agendamento.id)
    if conflito:
        return _voltar_com_erro(_mensagem_conflito(conflito, nova, duracao))
    agendamento.data_hora = nova
    db.session.commit()
    flash(f"Agendamento remarcado para {nova.strftime('%d/%m/%Y às %H:%M')}.", "success")
    return redirect(url_for("medico.medico_agenda_pessoal"))


# ---------- Resultado de exame (upload de PDF) ----------

def _pasta_resultados():
    pasta = os.path.join(current_app.instance_path, PASTA_RESULTADOS)
    os.makedirs(pasta, exist_ok=True)
    return pasta


@medico_bp.route("/agenda/<int:agendamento_id>/resultado", methods=["GET", "POST"])
@login_required
@staff_required
def resultado_upload(agendamento_id):
    query = Agendamento.query.filter(
        Agendamento.id == agendamento_id,
        filtro_escopo_atual(Agendamento.grupo_id, Agendamento.criado_por_id),
    )
    if eh_medico():
        query = query.filter(Agendamento.medico_id == current_user.id)
    agendamento = query.first_or_404()

    if request.method == "POST":
        arquivo = request.files.get("arquivo_pdf")
        if not arquivo or not arquivo.filename:
            flash("Selecione um arquivo PDF.", "danger")
            return redirect(url_for("medico.resultado_upload", agendamento_id=agendamento.id))
        if not arquivo.filename.lower().endswith(".pdf"):
            flash("Só é possível anexar arquivos PDF.", "danger")
            return redirect(url_for("medico.resultado_upload", agendamento_id=agendamento.id))

        nome_original = secure_filename(arquivo.filename)
        nome_salvo = f"{uuid.uuid4().hex}_{nome_original}"
        arquivo.save(os.path.join(_pasta_resultados(), nome_salvo))

        if agendamento.resultado:
            # Substitui o resultado anterior (mesmo agendamento não deveria
            # ter mais de um PDF de resultado).
            caminho_antigo = os.path.join(_pasta_resultados(), agendamento.resultado.caminho_arquivo)
            if os.path.exists(caminho_antigo):
                os.remove(caminho_antigo)
            agendamento.resultado.nome_arquivo = nome_original
            agendamento.resultado.caminho_arquivo = nome_salvo
            agendamento.resultado.enviado_por = current_user.nome
        else:
            db.session.add(ResultadoExame(
                agendamento_id=agendamento.id, nome_arquivo=nome_original,
                caminho_arquivo=nome_salvo, enviado_por=current_user.nome,
            ))
        db.session.commit()
        flash("Resultado anexado com sucesso. O paciente já pode baixá-lo pelo aplicativo.", "success")
        return redirect(url_for("medico.agenda"))

    return render_template("medico/resultado_upload.html", agendamento=agendamento)


# ---------- Perguntas pendentes (aprendizado da "IA") ----------

@medico_bp.route("/perguntas")
@login_required
@staff_required
def perguntas_pendentes():
    escopo = filtro_escopo_atual(PerguntaPendente.grupo_id, PerguntaPendente.criado_por_id)
    pendentes_q = PerguntaPendente.query.filter(escopo, PerguntaPendente.status == "pendente")
    # Respostas que a IA já rascunhou e estão esperando o médico revisar,
    # editar se precisar, e aprovar antes de irem para o paciente.
    aguardando_q = PerguntaPendente.query.filter(escopo, PerguntaPendente.status == "aguardando_aprovacao")

    if eh_medico():
        # O médico só acompanha perguntas sobre exames de sua
        # responsabilidade (mais as gerais, sem exame, se também administrar
        # pacientes) - vale mesmo pra quem tem perm_pacientes (ex.: médico
        # fundador de uma clínica com outros médicos na equipe): ter essa
        # permissão não deve fazer um médico ver perguntas sobre exames de
        # OUTRO médico. Ver _restringir_perguntas_para_medico.
        pendentes_q = _restringir_perguntas_para_medico(pendentes_q)
        aguardando_q = _restringir_perguntas_para_medico(aguardando_q)

    pendentes = pendentes_q.order_by(PerguntaPendente.criado_em.desc()).all()
    aguardando = aguardando_q.order_by(PerguntaPendente.criado_em.desc()).all()

    return render_template(
        "medico/perguntas.html", pendentes=pendentes, aguardando=aguardando,
    )


@medico_bp.route("/aprovacao-rapida")
@login_required
@staff_required
def aprovacao_rapida():
    """Aprovação rápida (pedido do Silvan, 2026-10-27): tudo o que espera o
    médico, em grade de cartões - rascunho da IA editável e "Aprovar" em
    cada um (ou várias de uma vez). Mesmas perguntas e permissões de
    medico.perguntas_pendentes; a aprovação usa medico.perguntas_responder."""
    escopo = filtro_escopo_atual(PerguntaPendente.grupo_id, PerguntaPendente.criado_por_id)
    consulta = PerguntaPendente.query.filter(escopo, PerguntaPendente.status.in_(("aguardando_aprovacao", "pendente")))
    if eh_medico():
        consulta = _restringir_perguntas_para_medico(consulta)
    # Por data de recebimento, da mais antiga (esperando há mais tempo) para a
    # mais nova - com ou sem rascunho (pedido do Silvan, 2026-10-27).
    itens = consulta.order_by(PerguntaPendente.criado_em.asc(), PerguntaPendente.id.asc()).all()
    return render_template("medico/aprovacao_rapida.html", itens=itens)


@medico_bp.route("/perguntas/configuracao", methods=["POST"])
@login_required
@staff_required
def perguntas_configuracao():
    """Pedido do Silvan (2026-09-13): liga/desliga a exigência de aprovação
    do médico antes de uma resposta de alimento/medicamento (calculada a
    partir do preparo cadastrado) ou da IA ir para o paciente (ver
    Grupo.aprovacao_perguntas_paciente / Usuario.
    aprovacao_perguntas_paciente, e app.routes_paciente.
    exige_aprovacao_pergunta, chamada tanto pelo chat web quanto pelo
    WhatsApp). Vale para todo o Grupo (equipe) quando há um; numa conta
    solo (sem Grupo), vale só para a própria conta. A base de FAQ (pergunta
    já respondida e aprovada antes) nunca passa por essa checagem - sempre
    responde direto, com ou sem este parâmetro.

    O controle morava só no portal de atendimento rápido (pedido do
    Silvan, 2026-09-14: "não deveria ficar no portal?"); movido pro painel
    principal em 2026-09-25 (pedido do Silvan, mesmo padrão de reorganização
    do painel daquele dia) - mesmo padrão de "origem" já usado em
    medico.perguntas_responder para voltar pra tela certa depois."""
    origem = request.form.get("origem")
    if origem == "painel":
        destino = "medico.dashboard"
    elif origem == "portal":
        # Compatibilidade com algum formulário antigo ainda em cache no
        # navegador de alguém - a tela não tem mais este controle, mas a
        # rota continua entendendo o valor antigo.
        destino = "medico.portal_atendimento"
    else:
        destino = "medico.perguntas_pendentes"
    # Checkbox desmarcado não é enviado pelo navegador (padrão HTML) - a
    # ausência do campo já significa "desativar".
    ativar = request.form.get("aprovacao_ativa") == "1"
    grupo_atual = empresa_atual()
    if grupo_atual:
        grupo_atual.aprovacao_perguntas_paciente = ativar
    else:
        current_user.aprovacao_perguntas_paciente = ativar
    db.session.commit()
    flash(
        "Aprovação do médico reativada: novas respostas de alimento/medicamento/IA voltam a esperar sua revisão."
        if ativar else
        "Aprovação do médico desativada: novas respostas de alimento/medicamento/IA vão direto para o paciente, sem esperar sua revisão.",
        "success",
    )
    return redirect(url_for(destino))


@medico_bp.route("/perguntas/configuracao/confiar-ia", methods=["POST"])
@login_required
@staff_required
def perguntas_configuracao_confiar_ia():
    """Pedido do Silvan (2026-10-27): com a aprovação desativada, escolhe
    confiar na IA também quando a resposta vem de FORA do preparo e do FAQ
    (conhecimento geral, medicamento/nome não cadastrado, divergência com a
    base) - ver Grupo.confiar_ia_fora_do_preparo e
    app.routes_paciente.confia_na_ia_fora_do_preparo. Vale para o Grupo
    (equipe) ou, numa conta solo, para a própria conta."""
    confiar = request.form.get("confiar_ia") == "1"
    grupo_atual = empresa_atual()
    if grupo_atual:
        grupo_atual.confiar_ia_fora_do_preparo = confiar
        aprovacao_ativa = grupo_atual.aprovacao_perguntas_paciente
    else:
        current_user.confiar_ia_fora_do_preparo = confiar
        aprovacao_ativa = current_user.aprovacao_perguntas_paciente
    db.session.commit()
    if confiar and aprovacao_ativa:
        flash("Confiança na IA ligada, mas ela só vale com a aprovação desativada - hoje todas as respostas ainda esperam a sua revisão.", "warning")
    elif confiar:
        flash("Você confia na IA: respostas fora do preparo e do FAQ (conhecimento geral, nome não cadastrado) também vão direto ao paciente.", "success")
    else:
        flash("Respostas fora do preparo e do FAQ voltam a esperar a sua revisão.", "success")
    return redirect(url_for("medico.dashboard"))


@medico_bp.route("/perguntas/respondidas")
@login_required
@staff_required
def perguntas_respondidas():
    # Tela separada da fila de pendentes (que fica só com o que exige ação)
    # para não poluir a tela principal com histórico - ver pedido do Silvan
    # de "despoluir" a tela de perguntas pendentes.
    escopo = filtro_escopo_atual(PerguntaPendente.grupo_id, PerguntaPendente.criado_por_id)
    respondidas_q = PerguntaPendente.query.filter(escopo, PerguntaPendente.status == "respondida")

    if eh_medico():
        respondidas_q = _restringir_perguntas_para_medico(respondidas_q)

    respondidas = respondidas_q.order_by(PerguntaPendente.respondida_em.desc()).limit(20).all()
    return render_template("medico/perguntas_respondidas.html", respondidas=respondidas)


def _pergunta_respondida_da_permissao(pergunta_id):
    """Busca a pergunta já respondida (mesmo escopo de sempre) e confere a
    mesma regra de permissão de medico.perguntas_responder - um médico só
    pode editar/excluir perguntas dos seus próprios exames (ou gerais, se
    também administra pacientes). Aborta com 404/flash+redirect quando não
    pode - chamadores tratam o retorno None como "já respondi, pode
    voltar"."""
    pergunta = PerguntaPendente.query.filter(
        PerguntaPendente.id == pergunta_id,
        filtro_escopo_atual(PerguntaPendente.grupo_id, PerguntaPendente.criado_por_id),
        PerguntaPendente.status == "respondida",
    ).first_or_404()

    if eh_medico():
        exame_proprio = pergunta.exame is not None and pergunta.exame.medico_pode_atender(current_user.id)
        geral_administravel = pergunta.exame is None and current_user.perm_pacientes
        if not exame_proprio and not geral_administravel:
            return None

    return pergunta


def _sincronizar_faq_da_pergunta_respondida(pergunta_pendente, pergunta_nova, resposta_nova):
    """Ao editar/excluir a resposta de uma PerguntaPendente já respondida
    (pedido do Silvan, 2026-09-29), aplica a MESMA mudança em qualquer item
    da base de FAQ criado a partir dela (mesma pergunta/exame/escopo, ver
    medico.perguntas_responder e app.routes_paciente.
    aprovar_pergunta_automaticamente, que sempre criam um FaqItem junto).
    Sem isso, corrigir/remover aqui não teria efeito nenhum na prática: a
    IA continuaria reaproveitando o texto antigo (possivelmente errado)
    pela base de FAQ para a próxima pergunta idêntica - a correção
    "sumiria" só da tela de histórico, não do comportamento real do chat.

    `resposta_nova=None` sinaliza exclusão (remove os itens de FAQ
    correspondentes em vez de atualizar); a busca do FaqItem usa sempre o
    texto ORIGINAL de `pergunta_pendente.pergunta` (antes de qualquer
    edição), já que é esse o texto com que o item de FAQ foi criado."""
    query_faq = FaqItem.query.filter(
        # O FAQ é gravado com a pergunta corrigida pela IA, quando houver.
        FaqItem.pergunta.in_({pergunta_pendente.pergunta, pergunta_pendente.pergunta_faq or pergunta_pendente.pergunta}),
        FaqItem.exame_id == pergunta_pendente.exame_id,
        FaqItem.grupo_id == pergunta_pendente.grupo_id,
        FaqItem.criado_por_id == pergunta_pendente.criado_por_id,
    )
    if resposta_nova is None:
        query_faq.delete(synchronize_session=False)
    else:
        query_faq.update(
            {"pergunta": pergunta_nova, "resposta": resposta_nova},
            synchronize_session=False,
        )


@medico_bp.route("/perguntas/respondidas/<int:pergunta_id>/editar", methods=["GET", "POST"])
@login_required
@staff_required
def pergunta_respondida_editar(pergunta_id):
    pergunta = _pergunta_respondida_da_permissao(pergunta_id)
    if pergunta is None:
        flash("Você só pode editar perguntas sobre os seus próprios exames.", "danger")
        return redirect(url_for("medico.perguntas_respondidas"))

    if request.method == "POST":
        pergunta_texto = request.form.get("pergunta", "").strip()
        resposta_texto = request.form.get("resposta", "").strip()

        if not pergunta_texto or not resposta_texto:
            flash("Pergunta e resposta são obrigatórias.", "danger")
            return render_template("medico/pergunta_respondida_form.html", pergunta=pergunta)

        # A tela mostra as datas deste paciente; o FAQ volta a ter marcadores.
        resposta_texto = generalizar_datas(resposta_texto, pergunta.agendamento_do_paciente)
        _sincronizar_faq_da_pergunta_respondida(pergunta, pergunta_texto, resposta_texto)
        pergunta.pergunta = pergunta_texto
        pergunta.resposta = resposta_texto
        db.session.commit()
        flash("Resposta atualizada (a base de conhecimento da IA foi corrigida junto).", "success")
        return redirect(url_for("medico.perguntas_respondidas"))

    return render_template("medico/pergunta_respondida_form.html", pergunta=pergunta)


@medico_bp.route("/perguntas/respondidas/<int:pergunta_id>/excluir", methods=["POST"])
@login_required
@staff_required
def pergunta_respondida_excluir(pergunta_id):
    pergunta = _pergunta_respondida_da_permissao(pergunta_id)
    if pergunta is None:
        flash("Você só pode excluir perguntas sobre os seus próprios exames.", "danger")
        return redirect(url_for("medico.perguntas_respondidas"))

    _sincronizar_faq_da_pergunta_respondida(pergunta, None, None)
    db.session.delete(pergunta)
    db.session.commit()
    flash("Pergunta removida do histórico (o item correspondente na base de conhecimento da IA também foi removido).", "success")
    return redirect(url_for("medico.perguntas_respondidas"))


@medico_bp.route("/portal")
@login_required
@staff_required
def portal_atendimento():
    """Portal de atendimento rápido: versão enxuta da fila de perguntas
    pendentes (mesmos dados de medico.perguntas_pendentes, mesmo login e
    permissões), sem o menu/barra lateral do app completo — pensada para o
    médico deixar como um atalho separado na tela de início do celular e
    abrir só para responder rápido, sem navegar pelo resto do sistema. É um
    acesso ADICIONAL: o painel completo continua funcionando normalmente,
    nada muda para quem usa só o menu de sempre."""
    escopo = filtro_escopo_atual(PerguntaPendente.grupo_id, PerguntaPendente.criado_por_id)
    pendentes_q = PerguntaPendente.query.filter(escopo, PerguntaPendente.status == "pendente")
    aguardando_q = PerguntaPendente.query.filter(escopo, PerguntaPendente.status == "aguardando_aprovacao")

    if eh_medico():
        pendentes_q = _restringir_perguntas_para_medico(pendentes_q)
        aguardando_q = _restringir_perguntas_para_medico(aguardando_q)

    pendentes = pendentes_q.order_by(PerguntaPendente.criado_em.desc()).all()
    aguardando = aguardando_q.order_by(PerguntaPendente.criado_em.desc()).all()

    # Histórico de conversas do paciente (mesma fonte usada em
    # medico.atendimento, aqui sem filtrar por agendamento específico) - dá
    # contexto pro médico antes de responder, sem precisar abrir o app
    # completo. Limitação já existente (não introduzida aqui): para
    # perguntas encaminhadas (origem "pendente"/"ia_aguardando"), o campo
    # ChatMensagem.resposta fica em branco mesmo depois de respondidas — a
    # resposta de verdade mora em PerguntaPendente.resposta, mostrada à
    # parte no card da própria pergunta.
    historico_por_paciente = {}
    for p in pendentes + aguardando:
        if p.paciente_id not in historico_por_paciente:
            historico_por_paciente[p.paciente_id] = (
                ChatMensagem.query.filter_by(paciente_id=p.paciente_id)
                .order_by(ChatMensagem.criado_em.desc())
                .limit(15)
                .all()
            )

    # O parâmetro de aprovação (ver medico.perguntas_configuracao) morava
    # aqui no portal; movido pro painel principal em 2026-09-25 (pedido do
    # Silvan) - não é mais calculado/exibido nesta tela.

    return render_template(
        "portal/atendimento.html",
        pendentes=pendentes, aguardando=aguardando,
        historico_por_paciente=historico_por_paciente,
    )


_LICENCA_LABELS = {
    "trial": ("Em teste", "info"),
    "ativa": ("Ativa", "success"),
    "inadimplente": ("Pendente de pagamento", "warning"),
    "bloqueada": ("Bloqueada", "danger"),
}


def _tipos_exame_da_especialidade():
    """Tipos de exame que a ESPECIALIDADE do médico logado enxerga na base
    compartilhada: os que listam a especialidade dele (comparação sem
    diferenciar maiúsculas) mais os que não têm nenhuma especialidade
    definida (visíveis a todos). Sem especialidade no cadastro -> lista vazia."""
    esp = (current_user.especialidade or "").strip().lower()
    if not esp:
        return []
    visiveis = []
    for tipo in tipos_exame_ordenados(apenas_ativos=True):
        lista = [e.lower() for e in tipo.lista_especialidades]
        if not lista or esp in lista:
            visiveis.append(tipo)
    return visiveis


@medico_bp.route("/base-compartilhada")
@login_required
@staff_required
def base_compartilhada():
    """Fatia 5 da "terceira IA" (pedido do Silvan, 2026-09-29): o MÉDICO vê
    a base compartilhada só da(s) parte(s) da sua especialidade (somente
    leitura) e sugere alterações ou itens novos - quem aprova é o dono
    (ver dono.base_sugestoes)."""
    if not eh_medico():
        flash("O FAQ do MedIA é exclusivo para médicos.", "info")
        return redirect(url_for("medico.dashboard"))
    tipos = _tipos_exame_da_especialidade()
    tipo_id = request.args.get("tipo", type=int)
    busca = request.args.get("q", "").strip()
    ids = [t.id for t in tipos]
    itens = []
    tipos_com_itens = []
    if ids:
        # O filtro só lista exames que têm itens no FAQ (pedido do Silvan,
        # 2026-10-21); "Sugerir um item novo" continua com todos.
        com_itens = {
            linha[0] for linha in db.session.query(BaseConhecimentoItem.tipo_exame_id).filter(
                BaseConhecimentoItem.status == "ativo", BaseConhecimentoItem.tipo_exame_id.in_(ids)
            ).distinct()
        }
        tipos_com_itens = [t for t in tipos if t.id in com_itens]
        consulta = BaseConhecimentoItem.query.filter(
            BaseConhecimentoItem.status == "ativo", BaseConhecimentoItem.tipo_exame_id.in_([tipo_id] if tipo_id in ids else ids)
        )
        itens = consulta.order_by(BaseConhecimentoItem.tipo_exame_id, BaseConhecimentoItem.id).all()
        itens = [i for i in itens if _contem_busca(busca, i.pergunta, i.resposta)][:300]
    minhas = BaseConhecimentoSugestao.query.filter_by(autor_usuario_id=current_user.id).order_by(
        BaseConhecimentoSugestao.criado_em.desc()).limit(30).all()
    return render_template("medico/base_compartilhada.html", tipos=tipos, tipos_com_itens=tipos_com_itens,
                           itens=itens, filtro_tipo=tipo_id, busca=busca, minhas=minhas)


def _contem_busca(busca, *textos):
    """Busca por texto livre nas telas de FAQ (pedido do Silvan, 2026-10-21):
    todas as palavras digitadas aparecem em algum dos textos, sem diferenciar
    acento, maiúscula e pontuação."""
    from app.faq_engine import normalizar

    palavras = normalizar(busca).split()
    if not palavras:
        return True
    alvo = normalizar(" ".join(t or "" for t in textos))
    return all(p in alvo for p in palavras)


@medico_bp.route("/base-compartilhada/sugerir", methods=["POST"])
@login_required
@staff_required
def base_compartilhada_sugerir():
    """Registra a sugestão (alteração de um item existente ou item novo) para
    o dono aprovar. O texto NÃO deve ter dados de paciente nem da clínica."""
    if not eh_medico():
        abort(403)
    item_id = request.form.get("item_id", type=int)
    pergunta = request.form.get("pergunta", "").strip()
    resposta = request.form.get("resposta", "").strip()
    motivo = request.form.get("motivo", "").strip()
    permitidos = {t.id for t in _tipos_exame_da_especialidade()}
    if item_id:
        item = BaseConhecimentoItem.query.get_or_404(item_id)
        tipo_id = item.tipo_exame_id
    else:
        item = None
        tipo_id = request.form.get("tipo_exame_id", type=int)
    if tipo_id not in permitidos:
        flash("Você só pode sugerir para tipos de exame da sua especialidade.", "danger")
        return redirect(url_for("medico.base_compartilhada"))
    if not pergunta or not resposta:
        flash("Pergunta e resposta são obrigatórias.", "danger")
        return redirect(url_for("medico.base_compartilhada", tipo=tipo_id))
    if item and pergunta == item.pergunta and resposta == item.resposta:
        flash("Nenhuma mudança em relação ao texto atual.", "info")
        return redirect(url_for("medico.base_compartilhada", tipo=tipo_id))
    # Uma sugestão pendente por médico e item: reenviar substitui a anterior.
    if item:
        anterior = BaseConhecimentoSugestao.query.filter_by(
            item_id=item.id, autor_usuario_id=current_user.id, status="pendente").first()
        if anterior:
            db.session.delete(anterior)
    db.session.add(BaseConhecimentoSugestao(
        item_id=item.id if item else None, tipo_exame_id=tipo_id, pergunta=pergunta, resposta=resposta,
        motivo=motivo or None, autor_usuario_id=current_user.id, autor_nome=current_user.nome, status="pendente",
    ))
    db.session.commit()
    flash("Sugestão enviada. O administrador vai analisar.", "success")
    return redirect(url_for("medico.base_compartilhada", tipo=tipo_id))


@medico_bp.route("/minha-licenca")
@login_required
@staff_required
def minha_licenca():
    """Fatia 8 (licença individual): tela informativa pro médico ver quando
    sua licença vence - a cobrança é por médico, não por Grupo, e vale desde
    o cadastro (decisão do Silvan). Por enquanto é só informativo: vencer
    não bloqueia o acesso (ver Usuario.verificar_vencimento_licenca)."""
    if not eh_medico():
        flash("Essa tela é só para contas de médico.", "warning")
        return redirect(url_for("medico.dashboard"))

    novos_meses = garantir_meses_licenca(current_user)
    mudou_status = current_user.verificar_vencimento_licenca()
    if mudou_status or novos_meses:
        db.session.commit()

    label, cor = _LICENCA_LABELS.get(current_user.licenca_status, (current_user.licenca_status, "secondary"))
    pagamentos = (
        LicencaPagamento.query.filter_by(usuario_id=current_user.id)
        .order_by(LicencaPagamento.mes.desc())
        .all()
    )
    # Pedido do Silvan (2026-09-10, licença anual): o mês vigente é o
    # "âncora" do ciclo anual (ver medico.licenca_escolher_ciclo) - achar
    # ele aqui pra saber se já existe um pagamento anual pendente
    # (mp_init_point preenchido, ainda não pago) a oferecer no botão
    # "Pagar agora (anual)".
    mes_atual = _primeiro_dia_do_mes_licenca(date.today())
    pagamento_mes_atual = next((p for p in pagamentos if p.mes == mes_atual), None)
    valor_anual_disponivel = current_user.valor_licenca_anual or PlataformaConfig.obter().valor_licenca_anual_padrao

    return render_template(
        "medico/minha_licenca.html",
        licenca_status=current_user.licenca_status,
        licenca_label=label,
        licenca_cor=cor,
        licenca_vencimento=current_user.licenca_vencimento,
        pagamentos=pagamentos,
        ciclo_licenca=current_user.ciclo_licenca,
        pode_trocar_ciclo=current_user.pode_trocar_ciclo_licenca(),
        valor_anual_disponivel=valor_anual_disponivel,
        pagamento_mes_atual=pagamento_mes_atual,
        agora=datetime.utcnow(),
        faltando_fiscal=dados_faltando_tomador(current_user),
    )


def _primeiro_dia_do_mes_licenca(d):
    """Mesma regra de app.models._primeiro_dia_do_mes (não exportada de
    lá) - normaliza uma data pro dia 1 do mês, pra comparar com
    LicencaPagamento.mes."""
    return date(d.year, d.month, 1)


@medico_bp.route("/minha-licenca/ciclo", methods=["POST"])
@login_required
@staff_required
def licenca_escolher_ciclo():
    """Pedido do Silvan (2026-09-10): o médico escolhe, sozinho, entre
    cobrança MENSAL (padrão) e ANUAL (valor independente, configurado pelo
    dono - ver PlataformaConfig.valor_licenca_anual_padrao/
    Usuario.valor_licenca_anual). Só permite a troca quando não há
    pendência de meses ANTERIORES ao vigente (ver
    Usuario.pode_trocar_ciclo_licenca) - o mês atual em aberto não
    atrapalha.

    Ao trocar PARA "anual", já gera a cobrança real no Mercado Pago na
    hora (autoatendimento - decisão do Silvan de não depender do dono
    clicar em nada, diferente do fluxo mensal onde é sempre o dono quem
    gera a cobrança) - se a geração falhar (Mercado Pago não configurado,
    etc.), o ciclo ainda assim muda para "anual", só o link de pagamento
    fica pendente (o dono pode gerar depois em /dono/usuarios, ou o
    médico tenta de novo mais tarde reabrindo esta tela - ver o botão
    "Gerar cobrança" condicional no template)."""
    if not eh_medico():
        flash("Essa tela é só para contas de médico.", "warning")
        return redirect(url_for("medico.dashboard"))

    novo_ciclo = request.form.get("ciclo")
    if novo_ciclo not in ("mensal", "anual"):
        flash("Escolha um ciclo de cobrança válido.", "danger")
        return redirect(url_for("medico.minha_licenca"))

    if novo_ciclo == current_user.ciclo_licenca:
        return redirect(url_for("medico.minha_licenca"))

    if not current_user.pode_trocar_ciclo_licenca():
        flash(
            "Você tem meses anteriores em aberto - regularize o pagamento pendente antes de "
            "trocar o ciclo de cobrança.",
            "danger",
        )
        return redirect(url_for("medico.minha_licenca"))

    if novo_ciclo == "anual":
        valor_anual = current_user.valor_licenca_anual or PlataformaConfig.obter().valor_licenca_anual_padrao
        if not valor_anual:
            flash(
                "Ainda não há um valor de licença anual configurado - fale com o administrador da "
                "plataforma antes de escolher essa opção.",
                "danger",
            )
            return redirect(url_for("medico.minha_licenca"))

        if current_user.valor_licenca_anual is None:
            # Mesma lógica de "fotografia" já usada pra valor_licenca_mensal
            # no cadastro: trava o valor individual do médico no valor
            # padrão vigente, sem depender do padrão global mudar depois.
            current_user.valor_licenca_anual = valor_anual

        current_user.ciclo_licenca = "anual"
        db.session.commit()

        garantir_meses_licenca(current_user)
        db.session.commit()
        mes_atual = _primeiro_dia_do_mes_licenca(date.today())
        pagamento_mes_atual = LicencaPagamento.query.filter_by(
            usuario_id=current_user.id, mes=mes_atual
        ).first()

        try:
            criar_preferencia_pagamento_anual(pagamento_mes_atual, valor_anual)
            db.session.commit()
            flash(
                "Ciclo de cobrança alterado para anual. Use o botão \"Pagar agora\" abaixo para "
                "concluir o pagamento no Mercado Pago.",
                "success",
            )
        except MercadoPagoNaoConfigurado:
            flash(
                "Ciclo alterado para anual, mas o Mercado Pago ainda não está configurado nesta "
                "instalação - fale com o administrador para gerar o link de pagamento.",
                "warning",
            )
        except Exception:
            current_app.logger.exception(
                "Falha ao criar cobrança anual no Mercado Pago para o usuário %s.", current_user.id
            )
            flash(
                "Ciclo alterado para anual, mas não foi possível gerar o link de pagamento agora - "
                "tente novamente reabrindo esta tela.",
                "warning",
            )
        return redirect(url_for("medico.minha_licenca"))

    # novo_ciclo == "mensal": só muda a preferência - o calendário mensal
    # já existente continua funcionando exatamente como antes (nenhum mês
    # precisa ser desfeito; se algum mês futuro já tivesse sido marcado
    # como pago por um ciclo anual anterior, ele continua pago).
    current_user.ciclo_licenca = "mensal"
    db.session.commit()
    flash("Ciclo de cobrança alterado para mensal.", "success")
    return redirect(url_for("medico.minha_licenca"))


@medico_bp.route("/minha-licenca/pagamentos/<int:pagamento_id>/pix", methods=["POST"])
@login_required
@staff_required
def minha_licenca_gerar_pix(pagamento_id):
    """Pedido do Silvan (2026-09-25): autoatendimento - o próprio médico
    gera o QR code Pix pra um mês em aberto, direto em "Minha licença",
    sem depender do dono clicar em nada (Pix é sempre ADICIONAL ao link
    de Checkout Pro que o dono possa ter gerado - ver
    app.mercadopago_integration.criar_cobranca_pix). Funciona tanto pra um
    mês mensal comum quanto pro mês-âncora de um ciclo anual (o
    `pagamento_id` já identifica exatamente qual registro).

    Cada clique gera um Pix NOVO (expira em ~30min, então reabrir esta
    rota depois de expirado é o caminho esperado pra "gerar de novo" - sem
    verificação especial de expiração aqui, o botão no template já cobre
    isso, ver minha_licenca.html)."""
    if not eh_medico():
        flash("Essa tela é só para contas de médico.", "warning")
        return redirect(url_for("medico.dashboard"))

    pagamento = LicencaPagamento.query.get_or_404(pagamento_id)
    if pagamento.usuario_id != current_user.id:
        abort(404)
    if pagamento.pago:
        flash("Este mês já está pago.", "warning")
        return redirect(url_for("medico.minha_licenca"))

    try:
        criar_cobranca_pix(pagamento)
    except MercadoPagoNaoConfigurado:
        flash(
            "O pagamento por Pix ainda não está disponível nesta instalação - fale com o "
            "administrador da plataforma.",
            "danger",
        )
        return redirect(url_for("medico.minha_licenca"))
    except ValueError as erro:
        flash(str(erro), "danger")
        return redirect(url_for("medico.minha_licenca"))
    except Exception as erro:
        current_app.logger.exception(
            "Falha ao gerar Pix no Mercado Pago para o pagamento %s.", pagamento.id
        )
        flash(f"Não foi possível gerar o Pix agora - tente novamente em instantes.{descrever_erro(erro)}", "danger")
        return redirect(url_for("medico.minha_licenca"))

    db.session.commit()
    flash(f"Pix gerado para o mês {pagamento.mes.strftime('%m/%Y')} - escaneie ou copie o código abaixo.", "success")
    return redirect(url_for("medico.minha_licenca"))


@medico_bp.route("/minha-licenca/pagamentos/<int:pagamento_id>/link", methods=["POST"])
@login_required
@staff_required
def minha_licenca_gerar_link(pagamento_id):
    """Pedido do Silvan (2026-09-29): autoatendimento do LINK de pagamento
    (Checkout Pro) - mesma ideia de minha_licenca_gerar_pix acima, só que
    pro link "Pagar agora". Antes, esse link só existia se o dono tivesse
    gerado em /dono/usuarios (ver dono.usuario_licenca_pagamento_cobrar,
    que continua existindo do jeito que estava); agora o próprio médico
    gera, mês a mês, direto no calendário de "Minha licença".

    Ciclo ANUAL: o único mês que pode ser cobrado é o mês-âncora (o mês
    vigente) e a cobrança é o valor anual de uma vez (mesmo fluxo de
    medico.licenca_escolher_ciclo) - gerar uma cobrança MENSAL avulsa pra
    quem está no anual duplicaria a cobrança, então é recusado.

    Cada clique gera uma preferência NOVA (sobrescreve mp_init_point) -
    útil se o link anterior tiver dado problema; o webhook confirma pelo
    external_reference, que é o mesmo pro mesmo mês."""
    if not eh_medico():
        flash("Essa tela é só para contas de médico.", "warning")
        return redirect(url_for("medico.dashboard"))

    pagamento = LicencaPagamento.query.get_or_404(pagamento_id)
    if pagamento.usuario_id != current_user.id:
        abort(404)
    if pagamento.pago:
        flash("Este mês já está pago.", "warning")
        return redirect(url_for("medico.minha_licenca"))

    try:
        if current_user.ciclo_licenca == "anual":
            if pagamento.mes != _primeiro_dia_do_mes_licenca(date.today()):
                flash(
                    "No ciclo anual, o pagamento é feito de uma vez pelo mês vigente - "
                    "não é possível gerar cobrança avulsa para este mês.",
                    "warning",
                )
                return redirect(url_for("medico.minha_licenca"))
            valor_anual = current_user.valor_licenca_anual or PlataformaConfig.obter().valor_licenca_anual_padrao
            if not valor_anual:
                flash(
                    "Ainda não há um valor de licença anual configurado - fale com o administrador "
                    "da plataforma.",
                    "danger",
                )
                return redirect(url_for("medico.minha_licenca"))
            criar_preferencia_pagamento_anual(pagamento, valor_anual)
        else:
            criar_preferencia_pagamento(pagamento)
    except MercadoPagoNaoConfigurado:
        flash(
            "O pagamento online ainda não está disponível nesta instalação - fale com o "
            "administrador da plataforma.",
            "danger",
        )
        return redirect(url_for("medico.minha_licenca"))
    except ValueError:
        flash(
            "Ainda não há um valor de licença definido para a sua conta - fale com o "
            "administrador da plataforma.",
            "danger",
        )
        return redirect(url_for("medico.minha_licenca"))
    except Exception as erro:
        current_app.logger.exception(
            "Falha ao gerar link de pagamento no Mercado Pago para o pagamento %s.", pagamento.id
        )
        flash(f"Não foi possível gerar o link de pagamento agora - tente novamente em instantes.{descrever_erro(erro)}", "danger")
        return redirect(url_for("medico.minha_licenca"))

    db.session.commit()
    flash(
        f"Link de pagamento gerado para o mês {pagamento.mes.strftime('%m/%Y')} - "
        "clique em \"Pagar agora\" para concluir.",
        "success",
    )
    return redirect(url_for("medico.minha_licenca"))


class PacienteMedicoConflitanteError(Exception):
    """Levantada por _paciente_teste_do_medico quando o CPF do médico já
    pertence a um Paciente de OUTRA pessoa (cadastrado_por_id diferente) -
    ver docstring da função para o motivo de não tentar resolver isso
    sozinho."""


def _paciente_esta_orfao(paciente):
    """True quando este Paciente não tem mais dono nenhum: nem dono
    pessoal (`cadastrado_por_id` nulo - caso comum depois que o médico/
    secretária que o cadastrou é excluído, ver app.exclusao_usuario, que
    só desvincula, nunca apaga o cadastro do paciente) nem vínculo a
    nenhuma clínica (nenhuma linha em GrupoPaciente). Usado por
    _paciente_teste_do_medico (pedido do Silvan, 2026-09-29) para
    distinguir um CPF "sobrando de teste antigo" - seguro de reaproveitar
    automaticamente - de um CPF que já pertence a uma pessoa/clínica de
    verdade ainda ativa, onde reaproveitar sozinho arriscaria misturar
    dados de gente diferente (ver docstring de _paciente_teste_do_medico
    sobre a decisão original de não resolver isso sozinho)."""
    if paciente.cadastrado_por_id is not None:
        return False
    return GrupoPaciente.query.filter_by(paciente_id=paciente.id).first() is None


def _paciente_teste_do_medico(medico, enviar_boas_vindas=True):
    """Get-or-create do Paciente do próprio médico - um por médico, criado
    sob demanda na primeira vez que ele testa a IA (ou já no cadastro
    dele, ver abaixo).

    Pedido do Silvan (2026-09-10, revisão desta mesma data): esse cadastro
    DEIXOU de ser um Paciente "de teste" (o campo Paciente.eh_teste, que
    o excluía de toda lista/contagem/relatório via
    _filtro_pacientes_da_empresa, não é mais usado aqui) - agora é um
    Paciente REAL como outro qualquer, criado desde o cadastro do médico,
    para que ele possa aprender a usar o sistema (agenda, atendimento,
    WhatsApp) na própria pele antes de usar com pacientes de verdade.
    Decisão explícita do Silvan, ciente de que isso o faz aparecer na
    agenda/relatórios/faturamento da própria clínica dele.

    `enviar_boas_vindas=False` (pedido do Silvan, 2026-09-10): usado só
    por auth.cadastro, que já manda a mensagem de boas-vindas ele mesmo
    (com um aviso extra pedindo pra cadastrar um preparo antes de testar,
    ver enviar_boas_vindas_whatsapp) - evita mandar a mensagem em
    DOBRO (uma sem aviso, daqui de dentro, e outra com aviso, de lá).
    Qualquer outro chamador (ex.: medico.testar_ia, pra médicos
    cadastrados antes desta mudança que ainda não têm esse paciente)
    continua com o comportamento de sempre.

    Pedido do Silvan (2026-09-06): usa o TELEFONE do próprio médico
    (Usuario.telefone, informado no cadastro dele) - assim, na primeira
    vez que ele usa esta tela, recebe no próprio WhatsApp a mesma
    mensagem de boas-vindas que um paciente de verdade recebe (ver
    app.whatsapp_envio.enviar_boas_vindas_whatsapp), podendo testar o
    fluxo completo (inclusive responder por lá) como se fosse paciente.

    Usa também o CPF e a DATA DE NASCIMENTO reais do médico
    (Usuario.cpf/Usuario.data_nascimento) - é isso que permite esse
    cadastro ser ENCONTRADO pela identificação por CPF + data de
    nascimento que o WhatsApp exige antes de aceitar perguntas (ver
    app.whatsapp_conversa._localizar_paciente). Sem Usuario.data_nascimento
    preenchida (médico cadastrado antes deste campo existir, ver
    auth.meus_dados) a identificação pelo WhatsApp continua não
    funcionando, mas a tela "Testar IA" funciona normalmente do mesmo
    jeito - só o teste pelo canal do WhatsApp de verdade depende disso.

    CPF já usado por OUTRA pessoa: localiza o Paciente do médico por
    (cadastrado_por_id=medico.id) primeiro - se ele já existe, seu CPF é
    só atualizado para acompanhar o do médico (ex.: corrigido depois em
    "Meus dados"), sem checar conflito (é o mesmo registro, mudando o
    próprio CPF). Só na CRIAÇÃO de um paciente novo para este médico, se o
    CPF dele já pertencer a um Paciente com outro cadastrado_por_id (ex.:
    o médico é paciente de verdade em outra clínica, ou dois médicos
    diferentes compartilhando família/erro de digitação de CPF), a
    criação é RECUSADA (levanta PacienteMedicoConflitanteError) em vez de
    tentar resolver sozinha - registro real, com histórico potencial de
    agendamentos/mensagens, então reassociar sozinho arriscaria misturar ou
    perder dados de outra pessoa. Cabe a quem chamou decidir manualmente
    (ex.: avisar o Silvan/dono para investigar o CPF duplicado).

    EXCEÇÃO (pedido do Silvan, 2026-09-29) - conflito ÓRFÃO: se o Paciente
    conflitante não tem mais dono nenhum (`cadastrado_por_id` nulo E sem
    nenhuma linha em GrupoPaciente - ver `_paciente_esta_orfao` acima),
    é seguro assumir que é sobra de um médico/secretária de teste já
    excluído (a exclusão de conta só desvincula o paciente, nunca apaga -
    ver app.exclusao_usuario) - nesse caso, o registro é reaproveitado e
    associado ao médico atual automaticamente, SEM levantar a exceção. A
    proteção contra reassociar sozinho continua valendo, sem exceção,
    para qualquer conflito com dono ativo (outra pessoa ou clínica).

    Médico SEM CPF cadastrado: `Paciente.cpf` é NOT NULL no banco (embora
    `Usuario.cpf` seja opcional, para não quebrar contas antigas de antes
    de o CPF virar obrigatório no cadastro, ver auth.cadastro) - nesse
    caso o paciente nasce com um CPF temporário sintético
    (`SEM-CPF-<usuario.id>`, nunca reaproveitado de outro médico) só para
    satisfazer a constraint; assim que o médico preencher o CPF de
    verdade (em "Meus dados"), a próxima chamada aqui substitui o
    sintético pelo real (mesmo caminho de "atualização" acima)."""
    paciente = Paciente.query.filter_by(cadastrado_por_id=medico.id).first()
    cpf_desejado = medico.cpf or f"SEM-CPF-{medico.id}"

    if paciente:
        # Mantém o cadastro em dia com os dados atuais do médico (ex.: ele
        # preencheu a data de nascimento depois, em "Meus dados").
        if cpf_desejado != paciente.cpf:
            conflito = Paciente.query.filter(
                Paciente.cpf == cpf_desejado, Paciente.id != paciente.id
            ).first()
            if conflito and not _paciente_esta_orfao(conflito):
                raise PacienteMedicoConflitanteError(
                    f"O CPF {cpf_desejado} já pertence a outro paciente cadastrado "
                    f"(id {conflito.id}, cadastrado por usuário {conflito.cadastrado_por_id}) - "
                    "não é possível atualizar automaticamente."
                )
            # Conflito órfão (sobra de teste antigo, sem dono nem clínica -
            # ver _paciente_esta_orfao) - descartado em favor do cadastro
            # ATUAL do médico, que é o que continua em uso.
            if conflito:
                db.session.delete(conflito)
            paciente.cpf = cpf_desejado
        paciente.nome = medico.nome
        paciente.data_nascimento = medico.data_nascimento
        paciente.telefone = medico.telefone
        db.session.commit()
        return paciente

    conflito = Paciente.query.filter_by(cpf=cpf_desejado).first()
    if conflito and not _paciente_esta_orfao(conflito):
        raise PacienteMedicoConflitanteError(
            f"O CPF {cpf_desejado} já pertence a outro paciente cadastrado "
            f"(id {conflito.id}, cadastrado por usuário {conflito.cadastrado_por_id}) - "
            "não é possível criar o cadastro deste médico como paciente."
        )
    if conflito:
        # Órfão (sobra de teste antigo, sem dono nem clínica) - reaproveita
        # o registro em vez de criar um novo, associando ao médico atual.
        conflito.nome = medico.nome
        conflito.data_nascimento = medico.data_nascimento
        conflito.telefone = medico.telefone
        conflito.cadastrado_por_id = medico.id
        db.session.commit()
        if enviar_boas_vindas:
            enviar_boas_vindas_whatsapp(conflito)
        return conflito

    paciente = Paciente(
        nome=medico.nome,
        cpf=cpf_desejado,
        data_nascimento=medico.data_nascimento,
        telefone=medico.telefone,
        cadastrado_por_id=medico.id,
        status_cadastro="aprovado",
    )
    db.session.add(paciente)
    db.session.commit()
    # Só na criação (não em reaproveitamentos futuros do mesmo cadastro) -
    # mesmo comportamento de "boas-vindas uma vez só" que vale para o
    # cadastro de paciente de verdade. Ver docstring acima sobre
    # `enviar_boas_vindas`.
    if enviar_boas_vindas:
        enviar_boas_vindas_whatsapp(paciente)
    return paciente


def _garantir_agendamento_teste(medico, paciente_teste, exame):
    """Get-or-update do Agendamento sintético (sem 'data_hora' real, é só
    uma âncora técnica) que representa "este exame está em preparo" para o
    paciente de teste - sem ele, a identificação por WhatsApp funciona
    (ver _paciente_teste_do_medico) mas a mensagem seguinte cai em
    MENSAGEM_SEM_EXAME_ATIVO (ver app.whatsapp_conversa._agendamentos_ativos,
    que só considera Agendamento com encerrado_em nulo) - a tela "Testar
    IA" nunca cria agendamento nenhum, só chama a IA/FAQ direto para o
    PreparoModelo escolhido.

    Pedido do Silvan (2026-09-10, mesmo pedido da data de nascimento):
    reaproveita um único agendamento de teste por médico (não um por
    exame testado) e apenas TROCA o exame nele a cada teste - assim, ao
    testar um exame diferente pela tela, o WhatsApp passa a mostrar esse
    novo exame em foco, sem acumular um agendamento "fantasma" por exame
    já testado alguma vez. Localizado por (paciente_id, encerrado_em nulo)
    - se por algum motivo já existir mais de um (não deveria), usa o mais
    recente e ignora os demais, sem apagá-los."""
    agendamento = (
        Agendamento.query.filter_by(paciente_id=paciente_teste.id, encerrado_em=None)
        .order_by(Agendamento.id.desc())
        .first()
    )
    agora = datetime.utcnow()
    if agendamento:
        agendamento.exame_id = exame.id
        agendamento.medico_id = medico.id
        agendamento.grupo_id = exame.grupo_id
        agendamento.criado_por_id = exame.criado_por_id
        agendamento.data_hora = agora
        db.session.commit()
        return agendamento

    agendamento = Agendamento(
        grupo_id=exame.grupo_id,
        criado_por_id=exame.criado_por_id,
        paciente_id=paciente_teste.id,
        exame_id=exame.id,
        medico_id=medico.id,
        data_hora=agora,
    )
    db.session.add(agendamento)
    db.session.commit()
    return agendamento


@medico_bp.route("/testar-ia", methods=["GET", "POST"])
@login_required
def testar_ia():
    """Pedido do Silvan (2026-09-05): tela onde o médico faz perguntas de
    teste à IA sobre os próprios preparos, para validar como o chat do
    paciente responderia antes de confiar nele de verdade.

    Decisão do Silvan: simular o FLUXO COMPLETO do paciente, não um atalho
    à parte - por isso reaproveita exatamente o mesmo caminho de
    app.routes_paciente.chat (responder_com_ia -> base de FAQ ->
    alimento/medicamento -> fila de aprovação), inclusive a fila de
    aprovação (medico.perguntas_pendentes) e o aprendizado de FAQ quando o
    médico aprova uma resposta de teste (ver medico.perguntas_responder) -
    o que também tem o efeito colateral desejável de já ir alimentando a
    base de conhecimento com perguntas que o médico antecipa que pacientes
    de verdade vão fazer. A chamada de IA conta no painel de custo do dono
    normalmente (mesmo ChamadaIA de sempre, ver app.custo_ia) - decisão do
    Silvan, já que usa a mesma API paga.

    Único desvio proposital do fluxo real: não notifica a equipe por push
    (ver app.push_notificacoes) quando a pergunta cai na fila de aprovação
    - é o próprio médico quem acabou de gerar esta pergunta de teste, não
    faz sentido alertá-lo de algo que ele mesmo já sabe que fez.

    Só médico usa (é conteúdo clínico do próprio médico, mesma restrição de
    quem pode editar um modelo de preparo - ver
    PreparoModelo.pode_ser_editado_por)."""
    if not eh_medico():
        flash("Essa tela é só para contas de médico.", "warning")
        return redirect(url_for("medico.dashboard"))

    exames_do_medico = [
        e for e in Exame.query.filter(filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id)).all()
        if e.medico_pode_atender(current_user.id) and e.preparo is not None
    ]

    resposta_ia = None
    pergunta_enviada = None
    exame_id_selecionado = None
    origem = None
    encaminhada = False

    if request.method == "POST":
        exame_id_selecionado = request.form.get("exame_id", "").strip()
        pergunta_enviada = request.form.get("pergunta", "").strip()
        exame_selecionado = next((e for e in exames_do_medico if str(e.id) == exame_id_selecionado), None)

        if not exame_selecionado:
            flash("Escolha um dos seus exames/preparos para testar.", "danger")
        elif not pergunta_enviada:
            flash("Digite uma pergunta para testar.", "danger")
        else:
            try:
                paciente_teste = _paciente_teste_do_medico(current_user)
            except PacienteMedicoConflitanteError:
                # Pedido do Silvan (2026-09-10): o CPF do médico já
                # pertence a outro Paciente cadastrado (não é mais
                # sobrescrito automaticamente, ver docstring de
                # _paciente_teste_do_medico) - avisa e não deixa a tela
                # quebrar com erro 500.
                flash(
                    "Não foi possível preparar seu cadastro de paciente para teste: "
                    "seu CPF já está em uso por outro cadastro de paciente na plataforma. "
                    "Fale com o suporte para revisar isso antes de usar o Testar IA.",
                    "danger",
                )
                return render_template(
                    "medico/testar_ia.html",
                    exames=exames_do_medico,
                    resposta_ia=None,
                    pergunta_enviada=pergunta_enviada,
                    exame_id_selecionado=exame_id_selecionado,
                    origem=None,
                    encaminhada=False,
                )
            # Pedido do Silvan (2026-09-10): garante que este paciente
            # tenha ESTE exame como "em preparo" - sem isso, mesmo já
            # identificado por CPF/data de nascimento, o WhatsApp
            # respondia "Não encontramos nenhum exame em preparo" (ver
            # _garantir_agendamento_teste e
            # app.whatsapp_conversa._agendamentos_ativos).
            _garantir_agendamento_teste(current_user, paciente_teste, exame_selecionado)
            grupo_id_ancora = exame_selecionado.grupo_id
            criado_por_id_ancora = exame_selecionado.criado_por_id

            # A IA é sempre consultada primeiro, igual ao chat real do
            # paciente (ver app.routes_paciente.chat) - a resposta dela só
            # vira rascunho aguardando aprovação, nunca é mostrada direto.
            resultado_ia = responder_com_ia(pergunta_enviada, exame_selecionado, paciente_id=paciente_teste.id)

            if resultado_ia and resultado_ia["final"]:
                origem = "ia_aguardando"
                pendente = PerguntaPendente(
                    grupo_id=grupo_id_ancora,
                    criado_por_id=criado_por_id_ancora,
                    paciente_id=paciente_teste.id,
                    exame_id=exame_selecionado.id,
                    pergunta=pergunta_enviada,
                    status="aguardando_aprovacao",
                    resposta_sugerida_ia=resultado_ia["final"],
                    resposta_bruta_claude=resultado_ia["por_provedor"]["Claude"],
                    resposta_bruta_chatgpt=resultado_ia["por_provedor"]["ChatGPT"],
                    resposta_bruta_gemini=resultado_ia["por_provedor"]["Gemini"],
                    resposta_bruta_base=resultado_ia["por_provedor"].get("Base"),
                    base_item_id=(resultado_ia.get("base") or {}).get("item_id"),
                    base_divergiu=(resultado_ia.get("base") or {}).get("divergiu"),
                    ias_com_erro=",".join(resultado_ia.get("falhas") or []) or None,
                    ias_situacao=formatar_situacao_ias(resultado_ia),
                    pesquisa_internet=(resultado_ia or {}).get("pesquisa_internet"),
                )
                db.session.add(pendente)
                db.session.commit()
                encaminhada = True
            else:
                faq_item, _score = buscar_resposta(
                    pergunta_enviada,
                    grupo_id=grupo_id_ancora,
                    exame_id=exame_selecionado.id,
                    criado_por_id=criado_por_id_ancora,
                )
                if faq_item:
                    faq_item.vezes_utilizada += 1
                    db.session.commit()
                    resposta_ia = resposta_para_paciente(faq_item.resposta, paciente_teste.id, exame_selecionado.id)
                    origem = "faq"
                else:
                    pendente = PerguntaPendente(
                        grupo_id=grupo_id_ancora,
                        criado_por_id=criado_por_id_ancora,
                        paciente_id=paciente_teste.id,
                        exame_id=exame_selecionado.id,
                        pergunta=pergunta_enviada,
                        ias_com_erro=(",".join(resultado_ia.get("falhas") or []) or None) if resultado_ia else None,
                        ias_situacao=formatar_situacao_ias(resultado_ia),
                        pesquisa_internet=(resultado_ia or {}).get("pesquisa_internet"),
                    )
                    db.session.add(pendente)
                    db.session.commit()
                    encaminhada = True
                    origem = "pendente"

            db.session.add(ChatMensagem(
                paciente_id=paciente_teste.id,
                exame_id=exame_selecionado.id,
                pergunta=pergunta_enviada,
                resposta=resposta_ia,
                origem=origem,
            ))
            db.session.commit()

    return render_template(
        "medico/testar_ia.html",
        exames=exames_do_medico,
        resposta_ia=resposta_ia,
        pergunta_enviada=pergunta_enviada,
        exame_id_selecionado=exame_id_selecionado,
        origem=origem,
        encaminhada=encaminhada,
    )


@medico_bp.route("/perguntas/<int:pergunta_id>/excluir", methods=["POST"])
@login_required
@staff_required
def perguntas_excluir(pergunta_id):
    """Apaga uma pergunta ainda sem resposta (pendente ou aguardando
    aprovação) sem responder ao paciente nem gravar no FAQ (pedido do
    Silvan, 2026-10-21: perguntas de teste/repetidas ficavam presas na
    fila). Mesma regra de quem pode responder. O histórico de conversa do
    paciente (ChatMensagem) fica como está."""
    destino = "medico.portal_atendimento" if request.form.get("origem") == "portal" else "medico.perguntas_pendentes"
    pergunta = PerguntaPendente.query.filter(
        PerguntaPendente.id == pergunta_id,
        PerguntaPendente.status != "respondida",
        filtro_escopo_atual(PerguntaPendente.grupo_id, PerguntaPendente.criado_por_id),
    ).first_or_404()
    if eh_medico():
        exame_proprio = pergunta.exame is not None and pergunta.exame.medico_pode_atender(current_user.id)
        geral_administravel = pergunta.exame is None and current_user.perm_pacientes
        if not exame_proprio and not geral_administravel:
            flash("Você só pode apagar perguntas sobre os seus próprios exames.", "danger")
            return redirect(url_for(destino))
    db.session.delete(pergunta)
    db.session.commit()
    flash("Pergunta apagada (o paciente não recebe resposta e nada vai para o FAQ).", "success")
    return redirect(url_for(destino))


@medico_bp.route("/perguntas/<int:pergunta_id>/responder", methods=["POST"])
@login_required
@staff_required
def perguntas_responder(pergunta_id):
    # Formulário pode vir tanto da tela cheia (medico/perguntas.html) quanto
    # do portal de atendimento rápido (portal/atendimento.html, ver
    # medico.portal_atendimento) - o campo oculto "origem" no form decide
    # para onde voltar depois, sem duplicar esta rota.
    origem = request.form.get("origem")
    destino = {"portal": "medico.portal_atendimento", "rapida": "medico.aprovacao_rapida"}.get(origem, "medico.perguntas_pendentes")
    # A "Aprovação rápida" envia por fetch (sem sair da tela): responde JSON e
    # descarta os avisos (flash) para não aparecerem depois, em outra tela.
    por_fetch = request.headers.get("X-Requested-With") == "fetch"

    def _terminar(ok=True, erro=None):
        if por_fetch:
            from flask import get_flashed_messages

            get_flashed_messages()
            return jsonify({"ok": ok, "erro": erro}), (200 if ok else 400)
        return redirect(url_for(destino))

    pergunta = PerguntaPendente.query.filter(
        PerguntaPendente.id == pergunta_id,
        filtro_escopo_atual(PerguntaPendente.grupo_id, PerguntaPendente.criado_por_id),
    ).first_or_404()

    # Mesma regra de quem PODE VER (ver _restringir_perguntas_para_medico):
    # um médico só responde perguntas dos seus próprios exames, mais as
    # gerais (sem exame) se também administrar pacientes - mesmo tendo
    # perm_pacientes, não pode responder pergunta de exame de outro médico.
    if eh_medico():
        exame_proprio = pergunta.exame is not None and pergunta.exame.medico_pode_atender(current_user.id)
        geral_administravel = pergunta.exame is None and current_user.perm_pacientes
        if not exame_proprio and not geral_administravel:
            flash("Você só pode responder perguntas sobre os seus próprios exames.", "danger")
            return _terminar(False, "Você só pode responder perguntas sobre os seus próprios exames.")

    resposta = request.form.get("resposta", "").strip()

    if not resposta:
        flash("Digite uma resposta antes de salvar.", "danger")
        return _terminar(False, "Digite uma resposta antes de aprovar.")

    if por_fetch and pergunta.status == "respondida":
        return _terminar(False, "Esta pergunta já foi respondida.")

    # Aprendizado da base de conhecimento compartilhada (fatia 4, ver
    # app.base_aprendizado): decidido ANTES de sobrescrever o status. Só
    # respostas de MÉDICO, e só quando há algo a aprender - resposta manual
    # a uma pergunta que a IA não soube responder ("pendente"), ou rascunho
    # da IA/base revisado pelo médico. Rascunho AUTOMÁTICO do preparo
    # cadastrado (sem nenhuma IA) é específico da clínica e não entra.
    aprender = None
    if eh_medico():
        veio_de_ia = bool(
            pergunta.resposta_bruta_claude or pergunta.resposta_bruta_chatgpt
            or pergunta.resposta_bruta_gemini or pergunta.resposta_bruta_base
        )
        if pergunta.status == "pendente":
            aprender = {"editou": True}
        elif pergunta.status == "aguardando_aprovacao" and veio_de_ia:
            sugerida = pergunta.para_paciente(pergunta.resposta_sugerida_ia) or ""
            aprender = {"editou": " ".join(resposta.lower().split()) != " ".join(sugerida.lower().split())}

    # O médico aprova o texto já com as datas deste paciente; o que fica
    # guardado (e vai para o FAQ) volta a ter marcadores no lugar delas,
    # para valer para outros pacientes (pedido do Silvan, 2026-10-21).
    resposta_paciente = resposta
    resposta = generalizar_datas(resposta, pergunta.agendamento_do_paciente)
    pergunta.resposta = resposta
    pergunta.status = "respondida"
    pergunta.respondida_por = current_user.nome
    pergunta.respondida_em = datetime.utcnow()

    # Flag "Salvar no Meu FAQ" (pedido do Silvan, 2026-10-21): o médico
    # escolhe se a resposta entra no FAQ (e responde sozinha da próxima
    # vez). Forms sem a opção (campo oculto "opcao_faq") mantêm o padrão
    # de sempre, salvar.
    salvar_faq = not request.form.get("opcao_faq") or request.form.get("salvar_faq") == "on"
    if not salvar_faq:
        # Resposta só para este paciente: também não ensina o FAQ do MedIA.
        aprender = None

    # "Aprendizado": a pergunta+resposta entra na base de FAQ para uso futuro
    novo_faq = None if not salvar_faq else FaqItem(
        # O item de FAQ nasce no MESMO escopo (filial/grupo, ou dono
        # pessoal se a pergunta era de uma conta solo) da pergunta respondida.
        clinica_id=pergunta.clinica_id,
        grupo_id=pergunta.grupo_id,
        criado_por_id=pergunta.criado_por_id,
        exame_id=pergunta.exame_id,
        # Com a digitação corrigida pela IA validadora, quando houver.
        pergunta=pergunta.pergunta_faq or pergunta.pergunta,
        resposta=resposta,
        criado_por=current_user.nome,
        respondido_por_id=current_user.id,
        respondido_em=datetime.utcnow(),
    )
    if novo_faq:
        db.session.add(novo_faq)
    db.session.commit()

    # Fatia 7 (ajuste): se a pergunta veio pelo WhatsApp, manda a resposta
    # de volta automaticamente pelo mesmo canal - sem isso, o paciente só
    # veria a resposta entrando na área web (ver whatsapp_envio.py sobre
    # a configuração necessária; sem ela, só pula o envio silenciosamente).
    if pergunta.telefone_whatsapp:
        from app.whatsapp_envio import enviar_mensagem_whatsapp

        # Nota: o texto de fato exibido ao paciente vem do template
        # aprovado na Meta (ver WHATSAPP_META_TEMPLATE_RESPOSTA em
        # app/whatsapp_envio.py) quando ele está configurado - hoje esse
        # template só tem pergunta+resposta, sem o menu de opções (ver
        # PLANO_WHATSAPP.md/decisão do Silvan: adicionar o menu exigiria
        # um novo template e nova aprovação da Meta, por ora adiado). O
        # paciente volta a ver o menu normalmente na próxima mensagem que
        # mandar, já que a pergunta não está mais pendente (ver
        # app.whatsapp_conversa._tem_pergunta_pendente).
        enviar_mensagem_whatsapp(
            pergunta.telefone_whatsapp,
            # Já com a digitação corrigida pela IA validadora, quando houver
            # (pedido do Silvan, 2026-10-21).
            f"Sobre sua pergunta \"{pergunta.pergunta_faq or pergunta.pergunta}\":\n\n{resposta_paciente}",
            content_variables=[pergunta.pergunta_faq or pergunta.pergunta, resposta_paciente],
        )

    if aprender is not None:
        from app.base_aprendizado import agendar_aprendizado

        agendar_aprendizado(pergunta.id, resposta, current_user.id, aprender["editou"])

    if salvar_faq:
        flash("Resposta salva e adicionada à base de conhecimento da IA.", "success")
    else:
        flash("Resposta enviada ao paciente (não foi salva no Meu FAQ).", "success")
    return _terminar()


# ---------- Base de FAQ (consulta/gestão manual) ----------

@medico_bp.route("/faq")
@login_required
@staff_required
def faq_lista():
    query = FaqItem.query.filter(filtro_escopo_atual(FaqItem.grupo_id, FaqItem.criado_por_id))
    if eh_medico():
        query = query.join(Exame, FaqItem.exame_id == Exame.id).filter(
            or_(Exame.medico_id == current_user.id, Exame.medicos_extra.any(id=current_user.id))
        )
    itens = query.order_by(FaqItem.criado_em.desc()).all()
    # Filtro por exame (só os que têm item) e busca por texto livre
    # (pedido do Silvan, 2026-10-21). "geral" = itens sem exame.
    exames_com_itens = sorted({i.exame for i in itens if i.exame}, key=lambda e: e.nome)
    tem_gerais = any(not i.exame_id for i in itens)
    filtro_exame = request.args.get("exame", "")
    busca = request.args.get("q", "").strip()
    if filtro_exame == "geral":
        itens = [i for i in itens if not i.exame_id]
    elif filtro_exame.isdigit():
        itens = [i for i in itens if i.exame_id == int(filtro_exame)]
    itens = [i for i in itens if _contem_busca(busca, i.pergunta, para_leitura(i.resposta))]
    # Janela "Adicionar manualmente" (pedido do Silvan, 2026-10-21): os
    # exames do select e, depois de um erro, os campos preenchidos.
    faq_form = session.pop("faq_novo_form", None) if request.args.get("novo") else None
    return render_template(
        "medico/faq_lista.html", itens=itens, exames=_exames_para_faq(),
        faq_form=faq_form, abrir_novo=bool(request.args.get("novo")),
        exames_com_itens=exames_com_itens, tem_gerais=tem_gerais, filtro_exame=filtro_exame, busca=busca,
    )


def _exames_para_faq():
    """Exames que podem receber um item do FAQ: os do escopo atual; para o
    médico, só os dele."""
    exames_query = Exame.query.filter(filtro_escopo_atual(Exame.grupo_id, Exame.criado_por_id))
    if eh_medico():
        exames_query = exames_query.filter(
            or_(Exame.medico_id == current_user.id, Exame.medicos_extra.any(id=current_user.id))
        )
    return exames_query.order_by(Exame.nome).all()


@medico_bp.route("/faq/novo", methods=["GET", "POST"])
@login_required
@staff_required
def faq_novo():
    filiais = filiais_atuais()
    exames = _exames_para_faq()

    if request.method == "POST":
        def _voltar_com_erro():
            """Veio da janela da lista? Volta para ela aberta, com os campos
            preenchidos (o motivo já foi para o flash)."""
            if request.form.get("origem") == "lista":
                session["faq_novo_form"] = {
                    c: request.form.get(c, "") for c in ("exame_id", "pergunta", "resposta", "clinica_id")
                }
                return redirect(url_for("medico.faq_lista", novo=1))
            return render_template("medico/faq_form.html", exames=exames)

        exame_id = request.form.get("exame_id", type=int)
        exame_escolhido = next((e for e in exames if e.id == exame_id), None)
        # Item vinculado a um exame nasce no Grupo DESSE exame; item geral
        # (sem exame) usa o Grupo escolhido no formulário. Fatia 6: sem
        # Grupo (conta solo), não há filial pra escolher - `filial` fica
        # None e o item nasce escopado pelo dono pessoal (criado_por_id).
        filial = exame_escolhido.grupo if exame_escolhido else _filial_do_form(filiais)

        if eh_medico():
            # O médico só pode criar itens de FAQ vinculados a um dos
            # seus próprios exames — não pode criar perguntas gerais.
            exame_valido = exame_id and any(e.id == exame_id for e in exames)
            if not exame_valido:
                flash("Escolha um dos seus exames para vincular a pergunta.", "danger")
                return _voltar_com_erro()

        pergunta = request.form.get("pergunta", "").strip()
        resposta = request.form.get("resposta", "").strip()

        if not pergunta or not resposta:
            flash("Pergunta e resposta são obrigatórias.", "danger")
            return _voltar_com_erro()

        if filiais and not filial:
            flash("Escolha a filial em que este item será cadastrado.", "danger")
            return _voltar_com_erro()

        item = FaqItem(
            grupo_id=filial.id if filial else None,
            criado_por_id=current_user.id if not filial else None,
            exame_id=exame_id,
            pergunta=pergunta,
            resposta=de_leitura(resposta),
            criado_por=current_user.nome,
            respondido_por_id=current_user.id,
            respondido_em=datetime.utcnow(),
        )
        db.session.add(item)
        db.session.commit()
        flash("Item adicionado à base de conhecimento.", "success")
        return redirect(url_for("medico.faq_lista"))

    return render_template("medico/faq_form.html", exames=exames)


@medico_bp.route("/faq/importar/modelo")
@login_required
@staff_required
def faq_importar_modelo():
    from app.faq_importacao import modelo_xlsx

    return send_file(io.BytesIO(modelo_xlsx()), as_attachment=True, download_name="modelo_meu_faq.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@medico_bp.route("/faq/importar", methods=["POST"])
@login_required
@staff_required
def faq_importar():
    """Passo 1: lê a planilha e mostra a conferência (nada é gravado ainda)."""
    from app.faq_importacao import ErroImportacao, ler_planilha
    from app.base_aprendizado import contem_dado_pessoal
    from app.faq_engine import normalizar

    arquivo = request.files.get("arquivo")
    if not arquivo or not arquivo.filename:
        flash("Selecione a planilha (.xlsx ou .csv).", "danger")
        return redirect(url_for("medico.faq_lista"))
    try:
        linhas = ler_planilha(arquivo.stream.read(), arquivo.filename)
    except ErroImportacao as erro:
        flash(str(erro), "danger")
        return redirect(url_for("medico.faq_lista"))

    filiais = filiais_atuais()
    exames = _exames_para_faq()
    por_nome = {normalizar(e.nome): e for e in exames}
    padrao = next((e for e in exames if e.id == request.form.get("exame_id", type=int)), None)
    filial_geral = _filial_do_form(filiais)
    existentes = {(i.exame_id, normalizar(i.pergunta)) for i in _faq_query_do_usuario_atual().all()}
    if not eh_medico():
        existentes |= {
            (None, normalizar(i.pergunta))
            for i in FaqItem.query.filter(filtro_escopo_atual(FaqItem.grupo_id, FaqItem.criado_por_id),
                                          FaqItem.exame_id.is_(None)).all()
        }

    itens, vistos = [], set()
    for l in linhas:
        exame = por_nome.get(normalizar(l["exame"])) if l["exame"] else padrao
        problema = None
        if not l["pergunta"] or not l["resposta"]:
            problema = "Falta a pergunta ou a resposta."
        elif l["exame"] and not exame:
            problema = f"Exame \"{l['exame']}\" não encontrado entre os seus exames."
        elif not exame and eh_medico():
            problema = "Sem exame: escolha um exame na janela de importação."
        elif not exame and filiais and not filial_geral:
            problema = "Item geral: escolha a filial na janela de importação."
        elif contem_dado_pessoal(l["pergunta"]) or contem_dado_pessoal(l["resposta"]):
            problema = "Tem telefone, CPF, e-mail, link ou valor em dinheiro - não entra no FAQ."
        else:
            chave = (exame.id if exame else None, normalizar(l["pergunta"]))
            if chave in existentes or chave in vistos:
                problema = "Já existe (mesma pergunta neste exame) - será ignorada."
            vistos.add(chave)
        itens.append({**l, "exame_id": exame.id if exame else None,
                      "exame_nome": exame.nome if exame else "Geral", "problema": problema})

    session["faq_importacao"] = {
        "itens": [i for i in itens if not i["problema"]],
        "filial_id": filial_geral.id if filial_geral else None,
    }
    return render_template("medico/faq_importar_conferir.html", itens=itens,
                           validos=sum(1 for i in itens if not i["problema"]))


@medico_bp.route("/faq/importar/confirmar", methods=["POST"])
@login_required
@staff_required
def faq_importar_confirmar():
    """Passo 2: grava o que passou na conferência (revalidando o acesso)."""
    dados = session.pop("faq_importacao", None)
    if not dados or not dados.get("itens"):
        flash("Nada para importar - envie a planilha de novo.", "danger")
        return redirect(url_for("medico.faq_lista"))
    exames = {e.id: e for e in _exames_para_faq()}
    filiais = filiais_atuais()
    filial_geral = next((f for f in filiais if f.id == dados.get("filial_id")), None)
    gravados = 0
    for i in dados["itens"]:
        exame = exames.get(i["exame_id"]) if i["exame_id"] else None
        if i["exame_id"] and not exame:
            continue
        filial = exame.grupo if exame else filial_geral
        if (not exame and eh_medico()) or (filiais and not filial):
            continue
        db.session.add(FaqItem(
            grupo_id=filial.id if filial else None,
            criado_por_id=current_user.id if not filial else None,
            exame_id=exame.id if exame else None,
            pergunta=i["pergunta"],
            resposta=de_leitura(i["resposta"]),
            criado_por=current_user.nome,
            respondido_por_id=current_user.id,
            respondido_em=datetime.utcnow(),
        ))
        gravados += 1
    db.session.commit()
    flash(f"{gravados} item(ns) importado(s) para o Meu FAQ.", "success")
    return redirect(url_for("medico.faq_lista"))


def _faq_query_do_usuario_atual():
    """Mesmo filtro de escopo/permissão usado em medico.faq_lista - extraído
    aqui para ser reaproveitado também nas rotas de editar/excluir (pedido
    do Silvan, 2026-09-29: a base de conhecimento precisa permitir editar e
    excluir um item, não só criar e listar)."""
    query = FaqItem.query.filter(filtro_escopo_atual(FaqItem.grupo_id, FaqItem.criado_por_id))
    if eh_medico():
        query = query.join(Exame, FaqItem.exame_id == Exame.id).filter(
            or_(Exame.medico_id == current_user.id, Exame.medicos_extra.any(id=current_user.id))
        )
    return query


@medico_bp.route("/faq/<int:item_id>/editar", methods=["GET", "POST"])
@login_required
@staff_required
def faq_editar(item_id):
    item = _faq_query_do_usuario_atual().filter(FaqItem.id == item_id).first_or_404()

    if request.method == "POST":
        pergunta = request.form.get("pergunta", "").strip()
        resposta = request.form.get("resposta", "").strip()

        if not pergunta or not resposta:
            flash("Pergunta e resposta são obrigatórias.", "danger")
            return render_template("medico/faq_form.html", item=item)

        item.pergunta = pergunta
        item.resposta = de_leitura(resposta)
        db.session.commit()
        flash("Item da base de conhecimento atualizado.", "success")
        return redirect(url_for("medico.faq_lista"))

    return render_template("medico/faq_form.html", item=item)


@medico_bp.route("/faq/<int:item_id>/excluir", methods=["POST"])
@login_required
@staff_required
def faq_excluir(item_id):
    item = _faq_query_do_usuario_atual().filter(FaqItem.id == item_id).first_or_404()
    db.session.delete(item)
    db.session.commit()
    flash("Item removido da base de conhecimento.", "success")
    return redirect(url_for("medico.faq_lista"))


# ---------- Dados Cadastrais (gerais, endereço, fiscais) ----------

@medico_bp.route("/clinica/configuracoes", methods=["GET", "POST"])
@medico_bp.route("/clinica/configuracoes/<int:filial_id>", methods=["GET", "POST"])
@login_required
@staff_required
@permissao_required("perm_dados_clinica")
def clinica_configuracoes(filial_id=None):
    # Fatia 5 (passo 4): não existe mais "várias filiais da mesma empresa"
    # para escolher via `filial_id` — o Grupo atual já É a única unidade.
    # O parâmetro de URL é ignorado (mantido só para não quebrar links/
    # favoritos antigos que ainda apontam para "/clinica/configuracoes/<id>").
    clinica = empresa_atual()

    if not clinica:
        # Fatia 6: conta solo, sem Grupo nenhum ainda - não há "dados da
        # clínica" pra configurar sem um Grupo (isso não é mais um erro,
        # só um estado válido; a pessoa cria um Grupo quando decidir
        # convidar alguém, ver routes_grupo.py:novo()).
        flash("Cadastre seu primeiro grupo antes de preencher os dados dele.", "info")
        return redirect(url_for("medico.filiais_lista"))

    if request.method == "POST":
        # Pedido do Silvan (2026-10-20): "Dados do grupo" ficou só com o
        # nome. Razão social, CNPJ, telefone, e-mail de contato e endereço
        # não eram usados em lugar nenhum do sistema (as colunas continuam
        # no banco, sem uso).
        nome = request.form.get("nome", "").strip()
        if not nome:
            flash("Informe o nome do grupo.", "danger")
            return redirect(url_for("medico.clinica_configuracoes", filial_id=filial_id))
        clinica.nome = nome
        db.session.commit()
        flash(f"Dados do grupo '{clinica.nome}' atualizados.", "success")
        return redirect(url_for("grupo.meus_grupos"))

    return render_template(
        "medico/clinica_configuracoes.html",
        clinica=clinica,
    )


# ---------- Dados Fiscais (inscrição estadual/CNAE/regime + emissão de NFS-e) ----------

@medico_bp.route("/clinica/dados-fiscais", methods=["GET", "POST"])
@medico_bp.route("/clinica/dados-fiscais/<int:filial_id>", methods=["GET", "POST"])
@login_required
@staff_required
@permissao_required("perm_dados_clinica")
def clinica_dados_fiscais(filial_id=None):
    """Tela própria (fora de "Dados Cadastrais") para os dados usados numa
    eventual nota fiscal: inscrição estadual, regime tributário, CNAE e a
    configuração de emissão de NFS-e. O código IBGE do município continua
    sendo mostrado aqui (só leitura), mas é preenchido em "Dados Cadastrais"
    a partir do CEP do endereço — não é um dado fiscal digitado à mão.

    Fatia 5 (passo 4): `filial_id` é ignorado (ver clinica_configuracoes
    acima) — o Grupo atual já é a única unidade a configurar."""
    clinica = empresa_atual()

    if not clinica:
        flash("Cadastre seu primeiro grupo antes de preencher os dados fiscais dele.", "info")
        return redirect(url_for("medico.filiais_lista"))

    if request.method == "POST":
        clinica.inscricao_estadual = request.form.get("inscricao_estadual", "").strip()
        clinica.regime_tributario = request.form.get("regime_tributario", "").strip()
        clinica.cnae = request.form.get("cnae", "").strip()

        db.session.commit()
        flash(f"Dados Fiscais de '{clinica.nome}' atualizados com sucesso.", "success")
        # Mesmo comportamento dos Dados Cadastrais: salvou -> fecha a
        # tela, voltando pra lista de locais.
        return redirect(url_for("medico.filiais_lista"))

    return render_template(
        "medico/clinica_dados_fiscais.html",
        clinica=clinica,
    )


@medico_bp.route("/clinica/emissao-fiscal", methods=["POST"])
@medico_bp.route("/clinica/emissao-fiscal/<int:filial_id>", methods=["POST"])
@login_required
@staff_required
@permissao_required("perm_dados_clinica")
def clinica_emissao_fiscal(filial_id=None):
    """Salva a configuração de emissão de NFS-e (ambiente, provedor,
    inscrição municipal, código de serviço, alíquota de ISS, série/número
    do RPS) — separado do formulário de "Dados fiscais" (inscrição
    estadual/regime/CNAE) porque fica em outro <form> na mesma página (ver
    medico/clinica_dados_fiscais.html). O upload do certificado digital em
    si tem sua própria rota, `clinica_certificado_upload`, abaixo.

    Fatia 5 (passo 4): `filial_id` é ignorado — o Grupo atual já é a única
    unidade a configurar."""
    clinica = empresa_atual()

    clinica.fiscal_ambiente = request.form.get("fiscal_ambiente", "homologacao").strip() or "homologacao"
    clinica.fiscal_modo_simulacao = request.form.get("fiscal_modo_simulacao") == "on"
    clinica.fiscal_simular_falha_conexao = request.form.get("fiscal_simular_falha_conexao") == "on"

    clinica.fiscal_provedor_emissao = request.form.get("fiscal_provedor_emissao", "nenhum").strip() or "nenhum"

    # O campo abaixo é um segredo (token do provedor) — o formulário nunca
    # mostra o valor real de volta (só um placeholder com pontos), então
    # só regravamos quando a pessoa realmente digita algo novo. Deixar em
    # branco mantém o valor já salvo sem alteração.
    token_novo = request.form.get("fiscal_provedor_token_api", "").strip()
    if token_novo:
        clinica.fiscal_provedor_token_cripto = criptografar_texto(token_novo)

    clinica.fiscal_inscricao_municipal = request.form.get("fiscal_inscricao_municipal", "").strip()
    clinica.fiscal_codigo_servico = request.form.get("fiscal_codigo_servico", "").strip()

    aliquota = request.form.get("fiscal_aliquota_iss", "").strip().replace(",", ".")
    try:
        clinica.fiscal_aliquota_iss = round(float(aliquota), 2) if aliquota else None
    except ValueError:
        clinica.fiscal_aliquota_iss = None

    clinica.fiscal_rps_serie = request.form.get("fiscal_rps_serie", "").strip() or None

    proximo_numero = request.form.get("fiscal_rps_proximo_numero", "").strip()
    clinica.fiscal_rps_proximo_numero = int(proximo_numero) if proximo_numero.isdigit() else None

    db.session.commit()
    flash("Dados fiscais de emissão atualizados com sucesso.", "success")
    return redirect(url_for("medico.clinica_dados_fiscais", filial_id=clinica.id))


@medico_bp.route("/clinica/certificado", methods=["POST"])
@medico_bp.route("/clinica/certificado/<int:filial_id>", methods=["POST"])
@login_required
@staff_required
@permissao_required("perm_dados_clinica")
def clinica_certificado_upload(filial_id=None):
    """Recebe o certificado digital e-CNPJ (.pfx/.p12) e a senha dele,
    valida que o arquivo realmente abre com essa senha (usando a biblioteca
    `cryptography`) e só então salva — o arquivo e a senha ficam
    criptografados no banco (ver app/cripto_fiscal.py), nunca em texto
    puro nem em disco.

    Fatia 5 (passo 4): `filial_id` é ignorado — o Grupo atual já é a única
    unidade a configurar."""
    clinica = empresa_atual()

    arquivo = request.files.get("certificado_arquivo")
    senha = request.form.get("certificado_senha", "")

    if not arquivo or not arquivo.filename:
        flash("Selecione o arquivo do certificado (.pfx) antes de enviar.", "danger")
        return redirect(url_for("medico.clinica_dados_fiscais", filial_id=clinica.id))

    if not senha:
        flash("Informe a senha do certificado.", "danger")
        return redirect(url_for("medico.clinica_dados_fiscais", filial_id=clinica.id))

    conteudo = arquivo.read()
    # Um certificado .pfx/.p12 normal tem poucos KB — um arquivo muito
    # maior do que isso quase certamente não é um certificado válido, então
    # rejeitamos antes mesmo de tentar abrir (evita gastar memória com um
    # upload indevido).
    if len(conteudo) > 5 * 1024 * 1024:
        flash("Arquivo muito grande para ser um certificado válido.", "danger")
        return redirect(url_for("medico.clinica_dados_fiscais", filial_id=clinica.id))

    try:
        _chave_privada, certificado, _cadeia = pkcs12.load_key_and_certificates(
            conteudo, senha.encode("utf-8")
        )
    except Exception:
        flash(
            "Não foi possível abrir o certificado — verifique se o arquivo "
            "é um .pfx/.p12 válido e se a senha está correta.",
            "danger",
        )
        return redirect(url_for("medico.clinica_dados_fiscais", filial_id=clinica.id))

    if certificado is None:
        flash("O arquivo enviado não contém um certificado válido.", "danger")
        return redirect(url_for("medico.clinica_dados_fiscais", filial_id=clinica.id))

    # Tentativa (best-effort) de extrair o CNPJ a partir do "Common Name" do
    # certificado — certificados e-CNPJ da ICP-Brasil costumam trazer o
    # CNPJ (14 dígitos) ali, no formato "RAZAO SOCIAL:CNPJ". Serve só para
    # exibição na tela; se não conseguir extrair, o certificado é salvo do
    # mesmo jeito.
    cnpj_extraido = None
    try:
        cn = certificado.subject.rfc4514_string()
        digitos = re.findall(r"\d{14}", cn)
        if digitos:
            cnpj_extraido = digitos[0]
    except Exception:
        cnpj_extraido = None

    if hasattr(certificado, "not_valid_after_utc"):
        validade = certificado.not_valid_after_utc.date()
    else:
        validade = certificado.not_valid_after.date()

    clinica.fiscal_certificado_pfx = criptografar_bytes(conteudo)
    clinica.fiscal_certificado_senha_cripto = criptografar_texto(senha)
    clinica.fiscal_certificado_cnpj = cnpj_extraido
    clinica.fiscal_certificado_validade = validade
    db.session.commit()

    flash("Certificado digital validado e salvo com sucesso.", "success")
    return redirect(url_for("medico.clinica_dados_fiscais", filial_id=clinica.id))


# ---------- "Meus Locais de Atendimento" -> "Meus Grupos" ----------
#
# Fatia 5: não existe mais "várias filiais dentro de uma empresa" - cada
# Grupo já é sua própria unidade completa. Criar um novo local de
# atendimento, entrar/sair de um, e ver a lista dos seus, é exatamente o
# que routes_grupo.py (novo/meus_grupos/selecionar/sair) já faz - em vez
# de duplicar essa lógica aqui, os endpoints antigos (usados em vários
# links/redirects deste arquivo e templates) viram redirecionamentos pra
# lá, preservando as URLs/nomes de rota já em uso.

@medico_bp.route("/filiais")
@login_required
def filiais_lista():
    return redirect(url_for("grupo.meus_grupos"))


@medico_bp.route("/filiais/nova", methods=["GET", "POST"])
@login_required
def filiais_nova():
    return redirect(url_for("grupo.novo"))


# ---------- Equipe (médicos e secretárias da clínica atual) ----------

@medico_bp.route("/equipe-membros")
@login_required
@staff_required
@permissao_required("perm_equipe")
def equipe_lista():
    """Fatia 5 (passo 4): a tela de equipe (listar membros, convidar por
    CPF, criar conta nova, remover, promover a administrador) passou a
    ser routes_grupo.py:convidar() - ela já cobre tudo isso pelo modelo
    Grupo/GrupoMembro/GrupoConvite (ver "Achado principal" no plano da
    Fatia 5). Esta rota só existe pra não quebrar os vários links/menus
    antigos que ainda apontam pra cá."""
    empresa = empresa_atual()
    if not empresa:
        flash("Cadastre seu primeiro grupo antes de gerenciar a equipe.", "info")
        return redirect(url_for("medico.filiais_lista"))
    return redirect(url_for("grupo.convidar", grupo_id=empresa.id))


@medico_bp.route("/equipe-membros/novo", methods=["GET", "POST"])
@login_required
@staff_required
@permissao_required("perm_equipe")
def equipe_novo():
    return redirect(url_for("medico.equipe_lista"))


@medico_bp.route("/equipe-membros/<int:usuario_id>/permissoes", methods=["GET", "POST"])
@login_required
@staff_required
@permissao_required("perm_equipe")
def equipe_permissoes(usuario_id):
    """Ajusta quais telas administrativas uma pessoa da equipe pode
    acessar. É uma permissão da conta - vale em qualquer Grupo em que a
    pessoa atue, não só neste.

    Fatia 5 (passo 4): a checagem de "essa pessoa faz parte da equipe
    deste tenant" passou a usar GrupoMembro (era ClinicaMembro) - ver
    _pessoa_da_empresa."""
    empresa = empresa_atual()
    if not empresa or not _pessoa_da_empresa(usuario_id, empresa):
        flash("Pessoa não encontrada na equipe deste grupo.", "danger")
        return redirect(url_for("medico.equipe_lista"))
    usuario_alvo = Usuario.query.get_or_404(usuario_id)

    if request.method == "POST":
        usuario_alvo.perm_pacientes = request.form.get("perm_pacientes") == "on"
        usuario_alvo.perm_equipe = request.form.get("perm_equipe") == "on"
        usuario_alvo.perm_dados_clinica = request.form.get("perm_dados_clinica") == "on"
        usuario_alvo.perm_medicos_preparo = request.form.get("perm_medicos_preparo") == "on"
        db.session.commit()
        flash(f"Permissões de {usuario_alvo.nome} atualizadas.", "success")
        return redirect(url_for("medico.equipe_lista"))

    return render_template("medico/equipe_permissoes.html", usuario_alvo=usuario_alvo)


# ---------- PWA da equipe: notificação push (ver app.push_notificacoes) ----------

@medico_bp.route("/push/vapid-public-key")
@login_required
@staff_required
def push_vapid_public_key():
    """Chave pública VAPID que o navegador precisa para o
    PushManager.subscribe(applicationServerKey=...) - sem ela configurada
    (ver gerar_chaves_vapid.py), o front-end simplesmente não tenta se
    inscrever (ver app/templates/base.html)."""
    return jsonify({"publicKey": current_app.config.get("VAPID_PUBLIC_KEY") or ""})


@medico_bp.route("/push/subscribe", methods=["POST"])
@login_required
@staff_required
def push_subscribe():
    """Salva (ou atualiza) a inscrição de push deste navegador/aparelho
    para o usuário logado - chamado pelo JS de base.html assim que o
    service worker registra e o usuário autoriza notificações."""
    dados = request.get_json(silent=True) or {}
    endpoint = dados.get("endpoint")
    chaves = dados.get("keys") or {}
    if not endpoint or not chaves.get("p256dh") or not chaves.get("auth"):
        return jsonify({"erro": "Dados de inscrição incompletos."}), 400

    existente = PushSubscription.query.filter_by(endpoint=endpoint).first()
    if existente:
        # Mesmo endpoint podendo agora pertencer a outra pessoa (ex.:
        # trocou de conta no mesmo navegador) - reatribui em vez de
        # duplicar, já que o endpoint é único por natureza.
        existente.usuario_id = current_user.id
        existente.p256dh = chaves["p256dh"]
        existente.auth = chaves["auth"]
    else:
        db.session.add(PushSubscription(
            usuario_id=current_user.id,
            endpoint=endpoint,
            p256dh=chaves["p256dh"],
            auth=chaves["auth"],
        ))
    db.session.commit()
    return jsonify({"ok": True})


@medico_bp.route("/push/unsubscribe", methods=["POST"])
@login_required
@staff_required
def push_unsubscribe():
    """Remove a inscrição deste navegador (ex.: usuário desativou a
    notificação nas configurações do PWA)."""
    dados = request.get_json(silent=True) or {}
    endpoint = dados.get("endpoint")
    if endpoint:
        PushSubscription.query.filter_by(endpoint=endpoint).delete()
        db.session.commit()
    return jsonify({"ok": True})



# ---------- "Fale com a gente" (dúvidas/sugestões/problemas p/ o dono) ----------

@medico_bp.route("/fale-com-a-gente", methods=["GET", "POST"])
@login_required
@staff_required
def fale_com_a_gente():
    """Canal simples do médico/secretária pro dono da plataforma (pedido
    do Silvan, 2026-09-25) - ver MensagemSuporte em app/models.py. Sem
    e-mail/WhatsApp: fica tudo registrado aqui mesmo, e a resposta do
    dono aparece nesta mesma tela quando ele responder (ver
    dono.mensagens_suporte_responder em app/routes_dono.py)."""
    if request.method == "POST":
        categoria = request.form.get("categoria", "duvida")
        if categoria not in MensagemSuporte.CATEGORIAS:
            categoria = "duvida"
        mensagem = request.form.get("mensagem", "").strip()
        if not mensagem:
            flash("Escreva sua mensagem antes de enviar.", "danger")
            return redirect(url_for("medico.fale_com_a_gente"))
        db.session.add(MensagemSuporte(
            usuario_id=current_user.id, categoria=categoria, mensagem=mensagem,
        ))
        db.session.commit()
        flash("Mensagem enviada! O dono da plataforma vai receber e responder por aqui mesmo.", "success")
        return redirect(url_for("medico.fale_com_a_gente"))

    minhas_mensagens = (
        MensagemSuporte.query.filter_by(usuario_id=current_user.id)
        .order_by(MensagemSuporte.criado_em.desc())
        .all()
    )
    return render_template(
        "medico/fale_com_a_gente.html",
        minhas_mensagens=minhas_mensagens,
        categorias=MensagemSuporte.CATEGORIAS,
    )



# ---------- Sininho de notificações ----------

@medico_bp.route("/ajuda", methods=["POST"])
@login_required
@staff_required
def ajuda_perguntar():
    """Chat de ajuda sobre o uso do app (botão "Ajuda" flutuante, pedido
    do Silvan, 2026-10-23 - ver app.ajuda_app). Recebe e devolve JSON."""
    from app.ajuda_app import responder

    dados = request.get_json(silent=True) or {}
    pergunta = (dados.get("pergunta") or "").strip()[:1000]
    if not pergunta:
        return jsonify({"erro": "Escreva sua dúvida."}), 400
    mensagem = responder(pergunta, current_user, tela=dados.get("tela"))
    return jsonify({
        "id": mensagem.id,
        "resposta": mensagem.resposta or "Não consegui responder agora. Você pode mandar sua dúvida para o suporte.",
        "nao_soube": mensagem.nao_soube,
    })


@medico_bp.route("/ajuda/<int:mensagem_id>/suporte", methods=["POST"])
@login_required
@staff_required
def ajuda_enviar_suporte(mensagem_id):
    """"Enviar para o suporte": a dúvida que a ajuda não resolveu vira uma
    mensagem do "Fale com a gente" (o dono responde por lá)."""
    mensagem = AjudaMensagem.query.filter_by(id=mensagem_id, usuario_id=current_user.id).first_or_404()
    if not mensagem.enviada_suporte:
        tela = f" (tela: {mensagem.tela})" if mensagem.tela else ""
        db.session.add(MensagemSuporte(
            usuario_id=current_user.id, categoria="duvida",
            mensagem=f"Dúvida enviada pela Ajuda do app{tela}:\n{mensagem.pergunta}",
        ))
        mensagem.enviada_suporte = True
        db.session.commit()
    return jsonify({"ok": True})


@medico_bp.route("/notificacoes/<int:notificacao_id>/abrir")
@login_required
@staff_required
def notificacao_abrir(notificacao_id):
    """Marca a notificação como lida e leva pro destino dela (ex.: de
    volta pro "Fale com a gente"), ou pro painel quando não há destino
    melhor (ver Notificacao.link_endpoint em app/models.py)."""
    notificacao = Notificacao.query.filter_by(id=notificacao_id, usuario_id=current_user.id).first_or_404()
    if not notificacao.lida:
        notificacao.lida = True
        db.session.commit()
    destino = notificacao.link_endpoint or "medico.dashboard"
    try:
        return redirect(url_for(destino))
    except Exception:
        return redirect(url_for("medico.dashboard"))


@medico_bp.route("/notificacoes/<int:notificacao_id>/lida", methods=["POST"])
@login_required
@staff_required
def notificacao_marcar_lida(notificacao_id):
    """Marca uma notificação como lida sem sair da tela (o sininho abre a
    mensagem num popup - ver base.html)."""
    notificacao = Notificacao.query.filter_by(id=notificacao_id, usuario_id=current_user.id).first_or_404()
    if not notificacao.lida:
        notificacao.lida = True
        db.session.commit()
    return jsonify({"ok": True})


@medico_bp.route("/notificacoes/popup/entendi", methods=["POST"])
@login_required
def notificacoes_popup_entendi():
    """"Entendi" do popup de anúncios (ver base.html e
    app.injetar_notificacoes): marca como lidos os anúncios que estavam no
    popup - só os do próprio usuário, e só os de popup. Sem @staff_required
    de propósito: o popup também aparece na tela de escolher o grupo (quem
    tem 2+ grupos ainda não escolheu nenhum), e o staff_required mandaria o
    "Entendi" de volta para essa escolha sem marcar nada. Anúncio não
    depende de grupo."""
    if not current_user.is_staff:
        return redirect(url_for("index"))
    ids = [int(i) for i in request.form.getlist("notificacao_id") if i.isdigit()]
    if ids:
        Notificacao.query.filter(
            Notificacao.id.in_(ids), Notificacao.usuario_id == current_user.id, Notificacao.popup.is_(True)
        ).update({"lida": True}, synchronize_session=False)
        db.session.commit()
    return redirect(request.referrer or url_for("medico.dashboard"))


@medico_bp.route("/notificacoes/marcar-todas-lidas", methods=["POST"])
@login_required
@staff_required
def notificacoes_marcar_todas_lidas():
    Notificacao.query.filter_by(usuario_id=current_user.id, lida=False).update({"lida": True})
    db.session.commit()
    return redirect(request.referrer or url_for("medico.dashboard"))
