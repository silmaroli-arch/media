import json
import logging
import os
import warnings
from datetime import datetime
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from flask import Flask
from app.extensions import db, login_manager

load_dotenv()  # lê variáveis do arquivo .env, se existir


def _configurar_logging():
    """Sem isso, o logger raiz do Python fica no nível padrão (WARNING) e
    qualquer `logger.info(...)` da aplicação é descartado silenciosamente -
    foi o que aconteceu com o log de diagnóstico de
    `app.ia_pdf_preparo.extrair_sugestao_de_pdf_com_ia` (2026-08-19): mesmo
    numa chamada bem-sucedida ao Gemini, a linha "Gemini devolveu: ..." não
    aparecia no `web.stdout.log` do Elastic Beanstalk, dando a falsa
    impressão de que a chamada nunca tinha sido concluída. Configurado no
    nível INFO pro logger raiz (afeta todo `logging.getLogger(__name__)` da
    aplicação que ainda não tiver handler próprio)."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _formatar_data_br(dt_utc):
    """Formata um datetime em UTC (sem timezone, como vem do banco) para o
    horário de Brasília (usado pela equipe) — mesmo formato usado tanto no
    rodapé "último deploy" quanto no histórico de versões da tela de
    login."""
    if not dt_utc:
        return "desconhecido"
    dt_br = dt_utc.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo("America/Sao_Paulo"))
    return dt_br.strftime("%d/%m/%Y %H:%M") + " (horário de Brasília)"


def _carregar_info_deploy(base_dir: str):
    """Lê o arquivo "deploy_info.json" (gerado automaticamente pelo pipeline
    de deploy do GitHub Actions, ver .github/workflows/deploy.yml) para saber
    qual commit, mensagem e em que horário este ambiente foi publicado por
    último.

    Em desenvolvimento local (ou se o arquivo não existir por qualquer
    motivo) simplesmente não mostra nada — não é um erro."""
    caminho = os.path.join(base_dir, "deploy_info.json")
    try:
        with open(caminho, "r", encoding="utf-8") as f:
            info = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None

    deploy_em_iso = info.get("deploy_em")
    deploy_em_dt = None
    if deploy_em_iso:
        try:
            # O pipeline grava o horário em UTC.
            deploy_em_dt = datetime.fromisoformat(deploy_em_iso.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            pass

    return {
        "commit": info.get("commit"),
        "commit_curto": info.get("commit_curto", "?"),
        "branch": info.get("branch", "?"),
        "mensagem": info.get("mensagem"),
        "deploy_em_dt": deploy_em_dt,
        "deploy_em_local": _formatar_data_br(deploy_em_dt) if deploy_em_dt else (deploy_em_iso or "desconhecido"),
    }


def _registrar_deploy_atual(info_deploy):
    """Grava uma linha no histórico de versões (tabela historico_deploy) na
    primeira vez que o app sobe depois de um deploy novo neste ambiente —
    a dedupe é pelo hash do commit, então reinícios do mesmo deploy (sem
    commit novo) não duplicam a linha. Cada ambiente (media-dev, media-qa,
    media-prod) tem seu próprio banco, então acumula seu próprio
    histórico. Roda dentro do app_context, depois do db.create_all() (ver
    create_app), então a tabela já existe."""
    if not info_deploy or not info_deploy.get("commit"):
        return
    from app.models import HistoricoDeploy
    try:
        ja_existe = HistoricoDeploy.query.filter_by(commit=info_deploy["commit"]).first()
        if ja_existe:
            return
        db.session.add(HistoricoDeploy(
            commit=info_deploy["commit"],
            commit_curto=info_deploy.get("commit_curto"),
            branch=info_deploy.get("branch"),
            mensagem=info_deploy.get("mensagem"),
            deploy_em=info_deploy.get("deploy_em_dt"),
        ))
        db.session.commit()
    except Exception:
        db.session.rollback()


def _carregar_historico_deploy(limite=10):
    """Últimos N deploys registrados neste ambiente, mais recente primeiro
    — usado só para mostrar "o que foi publicado" na tela de login, ao
    lado da data do último deploy."""
    from app.models import HistoricoDeploy
    try:
        registros = (
            HistoricoDeploy.query
            .order_by(HistoricoDeploy.deploy_em.desc().nullslast(), HistoricoDeploy.id.desc())
            .limit(limite)
            .all()
        )
    except Exception:
        return []
    return [
        {
            "commit_curto": r.commit_curto,
            "branch": r.branch,
            "mensagem": r.mensagem,
            "deploy_em_local": _formatar_data_br(r.deploy_em),
        }
        for r in registros
    ]


def _resolver_uri_banco(base_dir: str) -> str:
    uri = os.environ.get("DATABASE_URL")

    if not uri:
        warnings.warn(
            "DATABASE_URL não definida. Usando SQLite local apenas como fallback de "
            "emergência — configure o arquivo .env com a conexão do PostgreSQL. "
            "Veja .env.example."
        )
        return "sqlite:///" + os.path.join(base_dir, "preparo_exames.db")

    # Alguns provedores (Heroku, Render, algumas libs antigas) ainda entregam
    # a URL com o prefixo "postgres://", que o SQLAlchemy moderno não aceita.
    if uri.startswith("postgres://"):
        uri = uri.replace("postgres://", "postgresql://", 1)

    # Usamos o driver "psycopg" (versão 3) em vez do "psycopg2", porque ele
    # tem pacotes pré-compilados disponíveis para versões mais novas do
    # Python bem mais rápido (evita erros de compilação no Windows). O .env
    # continua simples, com "postgresql://" — aqui a gente troca por
    # "postgresql+psycopg://" para o SQLAlchemy usar o driver certo.
    if uri.startswith("postgresql://"):
        uri = uri.replace("postgresql://", "postgresql+psycopg://", 1)

    return uri


def create_app():
    _configurar_logging()

    app = Flask(__name__)
    base_dir = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "chave-secreta-para-demonstracao-troque-em-producao")
    app.config["SQLALCHEMY_DATABASE_URI"] = _resolver_uri_banco(base_dir)
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_pre_ping": True,  # evita erros de conexão "caída" em bancos remotos
    }

    # PWA da equipe / notificação push (ver app.push_notificacoes e
    # gerar_chaves_vapid.py) - sem essas 3 variáveis configuradas, o
    # recurso fica desligado sozinho (nenhuma rota quebra, o front-end só
    # não tenta se inscrever - mesmo padrão de "falha aberta" usado no
    # WhatsApp/whatsapp_envio.py quando as chaves da Meta não existem).
    app.config["VAPID_PUBLIC_KEY"] = os.environ.get("VAPID_PUBLIC_KEY")
    app.config["VAPID_PRIVATE_KEY"] = os.environ.get("VAPID_PRIVATE_KEY")
    app.config["VAPID_CLAIM_EMAIL"] = os.environ.get("VAPID_CLAIM_EMAIL")

    info_deploy = _carregar_info_deploy(base_dir)

    db.init_app(app)
    login_manager.init_app(app)

    from flask import session as sessao_flask
    from flask_login import user_logged_in, user_logged_out

    @user_logged_in.connect_via(app)
    @user_logged_out.connect_via(app)
    def _limpar_contexto_da_sessao(_sender, user=None, **_extra):
        """Zera o contexto de tenant guardado na sessão (empresa atual e a
        filial padrão de formulário) a cada login/logout — importante em
        computadores compartilhados (ex.: recepção da clínica), onde uma
        pessoa faz logout e outra entra no mesmo navegador. Fica aqui (e não
        em routes_auth) para valer para qualquer fluxo de login."""
        sessao_flask.pop("empresa_id", None)
        sessao_flask.pop("clinica_id", None)

    from app.models import Usuario

    @login_manager.user_loader
    def load_user(user_id):
        return Usuario.query.get(int(user_id))

    from app.routes_auth import auth_bp
    from app.routes_medico import medico_bp
    from app.routes_paciente import paciente_bp
    from app.routes_dono import dono_bp
    from app.routes_relatorios import relatorios_bp
    from app.routes_grupo import grupo_bp
    from app.routes_whatsapp import whatsapp_bp
    from app.routes_pagamentos_webhook import pagamentos_webhook_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(medico_bp)
    app.register_blueprint(paciente_bp)
    app.register_blueprint(dono_bp)
    app.register_blueprint(relatorios_bp)
    app.register_blueprint(grupo_bp)
    app.register_blueprint(whatsapp_bp)
    app.register_blueprint(pagamentos_webhook_bp)
    from app import acessos
    acessos.init_app(app)

    # Login com Google (só equipe) - sem GOOGLE_CLIENT_ID/SECRET fica desligado.
    from app import login_google
    login_google.init_app(app)

    @app.context_processor
    def _tester_no_template():
        from app.tester import estado as tester_estado

        return {"tester_estado": tester_estado}

    @app.template_filter("hora_br")
    def hora_br(valor, formato="%d/%m/%Y %H:%M"):
        """Data/hora gravada em UTC no banco (criado_em, *_em) como texto no
        horário de Brasília; '' quando vazio."""
        from app.fuso import utc_para_brasilia

        valor = utc_para_brasilia(valor)
        return valor.strftime(formato) if valor else ""

    @app.template_filter("hora_hhmm")
    def hora_hhmm(valor):
        """Formata um horário (objeto `time` do banco, ou string 'HH:MM'
        vinda de uma sugestão de importação) sempre como texto 'HH:MM',
        ou '' quando vazio — usado no formulário de preparo para não
        espalhar essa checagem em cada template."""
        if not valor:
            return ""
        if hasattr(valor, "strftime"):
            return valor.strftime("%H:%M")
        return str(valor)

    @app.template_filter("legivel")
    def marcadores_legiveis(texto):
        """Marcadores de dados do paciente ({data_exame}...) como
        "[data do exame]", para o Meu FAQ (ver app.marcadores_resposta)."""
        from app.marcadores_resposta import para_leitura
        return para_leitura(texto)

    @app.template_filter("telefone")
    def telefone_formatado(valor):
        """Telefone guardado só com dígitos (ver models.normalizar_telefone)
        mostrado com máscara: (27) 99999-9999 ou (27) 3333-4444. Aceita o
        55 do Brasil na frente. Fora desses tamanhos, mostra como está.
        Pedido do Silvan, 2026-10-21."""
        if not valor:
            return valor
        import re
        d = re.sub(r"\D", "", str(valor))
        if len(d) in (12, 13) and d.startswith("55"):
            d = d[2:]
        if len(d) == 11:
            return f"({d[:2]}) {d[2:7]}-{d[7:]}"
        if len(d) == 10:
            return f"({d[:2]}) {d[2:6]}-{d[6:]}"
        return valor

    @app.template_filter("usd_para_brl")
    def usd_para_brl(valor_usd):
        """Converte um valor em dólares (custo estimado de IA, ver
        app.custo_ia) pra reais, pela cotação fixa mantida em
        app.custo_ia.COTACAO_USD_PARA_BRL — usado nos painéis do dono pra
        mostrar o custo estimado nas duas moedas, já que ninguém no Brasil
        pensa em dólar no dia a dia. `None` passa direto (custo
        desconhecido continua desconhecido nas duas moedas)."""
        from app.custo_ia import COTACAO_USD_PARA_BRL
        if valor_usd is None:
            return None
        # `valor_usd` pode vir como `Decimal` quando lido direto de uma
        # coluna `db.Numeric` (ex.: ChamadaIA.custo_estimado_usd em
        # dono/custo_ia_detalhe.html) em vez de já ter passado por
        # `float()` (como os totais somados em Python em routes_dono.py) -
        # Decimal * float é um TypeError em Python (visto em produção,
        # 2026-08-21: 500 ao abrir o detalhe de chamadas de um usuário com
        # custo real registrado). `float()` aqui cobre os dois casos.
        return float(valor_usd) * COTACAO_USD_PARA_BRL

    @app.context_processor
    def _pdf_original_pendente():
        # PDF recém-importado que vira o preparo original ao salvar o
        # modelo (2026-10-24, ver app.preparo_pdf_original).
        from app.preparo_pdf_original import pendente_da_sessao

        return {"pdf_original_pendente": pendente_da_sessao}

    @app.context_processor
    def injetar_contexto_clinica():
        """Disponibiliza em todos os templates o GRUPO atual (o que
        delimita o que a pessoa vê - ver app/clinica_utils.py, Fatia 5), as
        "filiais" dele (sempre 0 ou 1 elemento a partir desta fatia - não
        existe mais "várias filiais numa empresa") e os grupos do usuário —
        para a navbar mostrar o grupo e o link de "trocar" (só quando há
        mais de um), e para as listas
        mostrarem a coluna "Filial" só quando faz diferença."""
        from flask_login import current_user
        if current_user.is_authenticated and current_user.is_staff:
            from app.clinica_utils import (
                clinica_atual, clinicas_do_usuario, empresa_atual,
                empresas_do_usuario, filiais_atuais,
            )
            filiais = filiais_atuais()
            return {
                "clinica_atual_navbar": clinica_atual(),
                "clinicas_do_usuario_navbar": clinicas_do_usuario(),
                "empresa_atual_navbar": empresa_atual(),
                "empresas_do_usuario_navbar": empresas_do_usuario(),
                "filiais_atuais_navbar": filiais,
                # True quando a pessoa atua em mais de uma filial — nesse
                # caso as telas mostram a filial de cada registro e pedem a
                # filial nos formulários de cadastro.
                "mostrar_filial": len(filiais) > 1,
            }
        return {}

    @app.context_processor
    def injetar_notificacoes():
        """Disponibiliza em todos os templates o sininho de notificações
        de médico/secretária (pedido do Silvan, 2026-09-25 - ver
        Notificacao em app/models.py): as mais recentes (lidas ou não,
        pra não sumir da lista assim que abre) e a contagem TOTAL de
        não-lidas (não só as que aparecem na lista curta, pra o número do
        badge não mentir quando houver mais de 10 acumuladas)."""
        from flask_login import current_user
        if current_user.is_authenticated and current_user.is_staff:
            from app.models import Notificacao
            notificacoes = (
                Notificacao.query.filter_by(usuario_id=current_user.id)
                .order_by(Notificacao.criado_em.desc())
                .limit(10)
                .all()
            )
            total_nao_lidas = Notificacao.query.filter_by(usuario_id=current_user.id, lida=False).count()
            # Anúncios que o dono marcou como popup e a pessoa ainda não leu:
            # abrem numa janela (base.html) até ela clicar em "Entendi".
            notificacoes_popup = []
            if total_nao_lidas:
                notificacoes_popup = (
                    Notificacao.query.filter_by(usuario_id=current_user.id, lida=False, popup=True)
                    .order_by(Notificacao.criado_em)
                    .limit(5)
                    .all()
                )
            return {
                "notificacoes_navbar": notificacoes,
                "notificacoes_nao_lidas_navbar": total_nao_lidas,
                "notificacoes_popup": notificacoes_popup,
            }
        return {}

    @app.context_processor
    def _injetar_ano_atual():
        """Ano do rodapé do site público (site/base_publico.html)."""
        from datetime import date
        return {"ano_atual": date.today().year}

    # Dados das páginas legais do site (pedido do Silvan, 2026-10-20 - o
    # Google exige Política de Privacidade para publicar o login com Google).
    DADOS_LEGAIS = {
        "controlador": "Silvan Martins de Oliveira",
        "email_privacidade": "privacidade@media.med.br",
        "atualizado_em": "20 de outubro de 2026",
    }

    @app.route("/privacidade")
    def privacidade():
        from flask import render_template
        return render_template("site/privacidade.html", **DADOS_LEGAIS)

    @app.route("/termos")
    def termos():
        from flask import render_template
        return render_template("site/termos.html", **DADOS_LEGAIS)

    @app.route("/")
    def index():
        from flask import redirect, url_for
        from flask_login import current_user
        if not current_user.is_authenticated:
            # Página de apresentação para quem chega em media.med.br sem
            # estar logado (pedido do Silvan, 2026-10-20) - com os botões de
            # cadastro e login. Os dias grátis vêm da mesma configuração
            # usada no cadastro (PlataformaConfig.trial_dias).
            from flask import render_template
            from app.models import PlataformaConfig
            import os
            tem_video = os.path.exists(os.path.join(app.static_folder, "video", "anuncio.mp4"))
            return render_template("site/inicio.html", trial_dias=PlataformaConfig.obter().trial_dias, tem_video=tem_video)
        if current_user.is_dono:
            return redirect(url_for("dono.dashboard"))
        if current_user.is_staff:
            return redirect(url_for("medico.dashboard"))
        return redirect(url_for("paciente.dashboard"))

    @app.route("/sw.js")
    def service_worker():
        """Service worker do PWA da equipe (ver app/static/sw.js) - servido
        na RAIZ do site (não em /static/sw.js) de propósito: o cabeçalho
        Service-Worker-Allowed abaixo é o que permite ao navegador dar
        escopo "/" a ele (senão o escopo ficaria limitado a "/static/", e
        notificações/clique não funcionariam fora dessa pasta)."""
        resposta = app.send_static_file("sw.js")
        resposta.headers["Service-Worker-Allowed"] = "/"
        resposta.headers["Cache-Control"] = "no-cache"
        return resposta

    @app.route("/manifest.json")
    def manifest_pwa():
        resposta = app.send_static_file("manifest.json")
        resposta.headers["Content-Type"] = "application/manifest+json"
        return resposta

    with app.app_context():
        db.create_all()
        _registrar_deploy_atual(info_deploy)
        historico_deploy_lista = _carregar_historico_deploy()

    # Encerramento automático de conversas de WhatsApp por inatividade
    # (introduzido a pedido do Silvan em 2026-09-12, removido a pedido dele
    # em 2026-09-24 - ver HANDOFF_CHAT.md) - o módulo app.whatsapp_encerramento
    # e a thread em segundo plano que ele iniciava aqui não existem mais; a
    # conversa volta a só "expirar" em silêncio (ver
    # app.models.ConversaWhatsapp.expirada), sem nenhum aviso proativo nem
    # remoção do registro por inatividade.

    @app.context_processor
    def injetar_info_deploy():
        # Disponível em TODOS os templates (não só para quem está logado),
        # para dar para checar se o deploy automático rodou até na tela de
        # login. Lido uma única vez na inicialização do app, não a cada
        # requisição.
        return {"versao_info": info_deploy, "historico_deploy": historico_deploy_lista}

    return app
