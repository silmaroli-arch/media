"""Área do dono: pacientes por médico (2026-12-31)."""
from app import create_app, db
from app.models import Agendamento, Exame, Grupo, GrupoMembro, GrupoPaciente, Paciente, Usuario
from app.routes_dono import _pacientes_por_medico, _usuarios_com_custo

app = create_app()
app.config["WTF_CSRF_ENABLED"] = False


def checar(nome, condicao):
    print(f"[{'OK' if condicao else 'FALHOU'}] {nome}")
    assert condicao, nome


with app.app_context():
    medicos = Usuario.query.filter_by(tipo="medico").order_by(Usuario.id).all()
    m1 = medicos[0]
    gids = {gm.grupo_id for gm in GrupoMembro.query.filter_by(usuario_id=m1.id, ativo=True)}
    esperado = db.session.query(GrupoPaciente.paciente_id).filter(GrupoPaciente.grupo_id.in_(gids)).distinct().count()
    ids = {gm.usuario_id: {g.grupo_id for g in GrupoMembro.query.filter_by(usuario_id=gm.usuario_id, ativo=True)} for gm in GrupoMembro.query.filter_by(ativo=True)}
    r = _pacientes_por_medico([m.id for m in medicos], ids)
    checar("Médico com grupo(s) conta os pacientes do(s) grupo(s) (distintos)", r[m1.id]["cadastrados"] == esperado)

    # conta solo: conta só quem ele cadastrou
    solo = Usuario(nome="Dr. Solo", email="solo@t.com", senha_hash="x", tipo="medico", ativo=True)
    db.session.add(solo); db.session.flush()
    for i in range(3):
        db.session.add(Paciente(nome=f"P{i}", cpf=f"000.000.000-0{i}", cadastrado_por_id=solo.id))
    db.session.commit()
    r = _pacientes_por_medico([solo.id], {})
    checar("Conta solo conta os cadastrados por ele", r[solo.id]["cadastrados"] == 3 and r[solo.id]["com_agendamento"] == 0)

    # com agendamento: distintos por paciente
    p = Paciente.query.filter_by(cadastrado_por_id=solo.id).first()
    ex = Exame.query.first()
    from datetime import datetime, timedelta
    for d in (1, 2):
        db.session.add(Agendamento(paciente_id=p.id, exame_id=ex.id, medico_id=solo.id, data_hora=datetime.utcnow() + timedelta(days=d)))
    db.session.commit()
    r = _pacientes_por_medico([solo.id], {})
    checar("Com agendamento conta pacientes distintos, não agendamentos", r[solo.id]["com_agendamento"] == 1)

    linhas = _usuarios_com_custo()
    por_tipo = {l["usuario"].id: l for l in linhas}
    checar("Secretária não tem contagem", all(l["pacientes"] is None for l in linhas if l["usuario"].tipo == "secretaria"))
    checar("Médico tem contagem na lista", por_tipo[solo.id]["pacientes"]["cadastrados"] == 3)

c = app.test_client()
c.post("/login", data={"identificador": "dono@plataforma.com", "senha": "123456"})
html = c.get("/dono/").get_data(as_text=True)
checar("Painel do dono mostra a coluna Pacientes", "<th title=\"Pacientes do médico\">Pacientes</th>" in html and "com agendamento" in html)
html = c.get("/dono/usuarios").get_data(as_text=True)
checar("Tela de usuários mostra a coluna", "Pacientes</th>" in html)
print("TUDO OK")
