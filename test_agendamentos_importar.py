"""Importar vários agendamentos: planilha e print de agenda (2026-12-04)."""
import io
import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from openpyxl import Workbook

from app import create_app, db
from app.agendamentos_importacao import ErroImportacao, ler_planilha, modelo_xlsx
from app.models import Agendamento, ChamadaIA, Exame, Grupo, Paciente

app = create_app()
app.config["WTF_CSRF_ENABLED"] = False


def checar(nome, condicao):
    print(f"[{'OK' if condicao else 'FALHOU'}] {nome}")
    assert condicao, nome


def xlsx(linhas):
    wb = Workbook()
    for l in linhas:
        wb.active.append(l)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


# ---------- leitura ----------
checar("Planilha padrão lê 1 exemplo", len(ler_planilha(modelo_xlsx(), "m.xlsx")) == 1)
import datetime as dt
lidas = ler_planilha(xlsx([["Nome", "Procedimento", "Data e hora", "Profissional"], ["Ana", "Colonoscopia", dt.datetime(2030, 5, 3, 9, 15), "Dr. X"]]), "a.xlsx")
checar("Célula de data/hora do Excel vira data e hora", lidas[0]["data"] == "03/05/2030" and lidas[0]["hora"] == "09:15" and lidas[0]["medico"] == "Dr. X")
lidas = ler_planilha(xlsx([["Paciente", "Exame", "Data", "Hora"], ["Ana", "X", dt.date(2030, 5, 3), dt.time(14, 30)]]), "a.xlsx")
checar("Hora do Excel (time) é lida", lidas[0]["hora"] == "14:30")
try:
    ler_planilha(xlsx([["Paciente", "Exame"], ["a", "b"]]), "a.xlsx")
    checar("Cabeçalho sem Data é recusado", False)
except ErroImportacao:
    checar("Cabeçalho sem Data é recusado", True)

# ---------- rotas (secretária) ----------
c = app.test_client()
c.post("/login", data={"email": "secretaria@clinicavitoria.com", "senha": "123456"})
with app.app_context():
    grupo_id = Grupo.query.filter_by(nome="Clínica Vitória").first().id
c.post("/equipe/clinica", data={"clinica_id": str(grupo_id)}, follow_redirects=True)
html = c.get("/equipe/medico-agenda").get_data(as_text=True)
checar("Botão 'Importar vários' e janela na agenda", "Importar vários" in html and "agenda/importar/planilha" in html and "agenda/importar/print" in html)
checar("Baixar planilha padrão", c.get("/equipe/agenda/importar/modelo").status_code == 200)

with app.app_context():
    pac = Paciente.query.filter(Paciente.nome == "João Pereira").first()
    exame = Exame.query.filter(Exame.associado.is_(True)).first()
    nome_pac, nome_exame, dur = pac.nome, exame.nome, exame.duracao_minutos or 0
    nome_med = exame.medico.nome
    med_id = exame.medico_id
    ags_antes = Agendamento.query.count()
d1 = date.today() + timedelta(days=30)
f = lambda d: d.strftime("%d/%m/%Y")
linhas = [
    ["Paciente", "Exame", "Data", "Hora", "Médico"],
    [nome_pac, nome_exame, f(d1), "08:00", nome_med],                    # ok
    [nome_pac, nome_exame, f(d1), "08:00", nome_med],                    # conflita com a linha 1
    ["Pessoa Inexistente", nome_exame, f(d1), "10:00", nome_med],        # paciente não cadastrado
    [nome_pac, "Exame Fantasma", f(d1), "11:00", nome_med],              # exame inexistente
    [nome_pac, nome_exame, "01/01/2020", "09:00", nome_med],             # já passou
    [nome_pac, nome_exame, f(d1) , "", nome_med],                        # sem hora
]
r = c.post("/equipe/agenda/importar/planilha", data={"arquivo": (io.BytesIO(xlsx(linhas)), "a.xlsx")}, content_type="multipart/form-data")
h = r.get_data(as_text=True)
checar("Conferência: 1 de 6 pronto e cada problema explicado", r.status_code == 200 and "1 de 6" in h and "não está cadastrado" in h
       and "não existe entre os exames" in h and "já passou" in h and "Conflita com a linha 1" in h and "Horário não informado" in h)
with app.app_context():
    checar("Nada gravado antes de confirmar", Agendamento.query.count() == ags_antes)

# confirma a 1ª (já pronta) e a 3ª corrigida na tela
form = {"marcar": ["0", "1"],
        "medico_0": str(med_id), "medico_1": str(med_id), "paciente_0": nome_pac, "exame_0": nome_exame, "data_0": f(d1), "hora_0": "08:00", "cpf_0": "", "observacoes_0": "Trazer exames anteriores",
        "paciente_1": "Pessoa Inexistente", "exame_1": nome_exame, "data_1": f(d1), "hora_1": "10:00", "cpf_1": "", "observacoes_1": ""}
r = c.post("/equipe/agenda/importar/confirmar", data=form)
h = r.get_data(as_text=True)
checar("Grava a válida e devolve para correção a que ainda tem problema", r.status_code == 200 and "1 agendamento(s) importado(s)" in h and "Pessoa Inexistente" in h)
with app.app_context():
    novos = Agendamento.query.order_by(Agendamento.id.desc()).limit(1).all()
    checar("1 agendamento novo com observação e médico definido", Agendamento.query.count() == ags_antes + 1
           and novos[0].observacoes == "Trazer exames anteriores" and novos[0].medico_id and novos[0].data_hora.strftime("%H:%M") == "08:00")
# repetir não duplica (conflita com o já gravado)
r = c.post("/equipe/agenda/importar/confirmar", data={k: v for k, v in form.items() if k.endswith("_0") or k == "marcar"} | {"marcar": ["0"]})
checar("Repetir o mesmo horário: conflito, não duplica", r.status_code == 200)
with app.app_context():
    checar("Total continua +1", Agendamento.query.count() == ags_antes + 1)
checar("Nada marcado: volta com aviso", c.post("/equipe/agenda/importar/confirmar", data={}).status_code == 302)

# ---------- print de agenda ----------
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50
d2 = date.today() + timedelta(days=31)
resposta = json.dumps({"agendamentos": [
    {"paciente": nome_pac, "exame": nome_exame, "data": f(d2), "hora": "14:00", "medico": nome_med},
    {"paciente": "Fulano Sem Cadastro", "exame": nome_exame, "data": f(d2), "hora": "15:00"}], "observacao": ""})
uso = SimpleNamespace(texto=resposta, modelo="g", entrada=500, saida=60, provedor="Gemini")
with app.app_context():
    antes = ChamadaIA.query.filter_by(tipo_uso="print_agenda").count()
with patch("app.ia_print_paciente._clientes", return_value={"Claude": lambda: None, "ChatGPT": lambda: None, "Gemini": lambda: object()}), \
     patch("app.ia_print_paciente._chamar_com_imagem", return_value=uso):
    r = c.post("/equipe/agenda/importar/print", data={"imagem": (io.BytesIO(PNG), "l.png")}, content_type="multipart/form-data")
h = r.get_data(as_text=True)
checar("Print de agenda: 1 de 2 pronto, o outro explicado", r.status_code == 200 and "1 de 2" in h and "confira cada linha" in h and "não está cadastrado" in h)
with app.app_context():
    checar("Custo registrado como print_agenda", ChamadaIA.query.filter_by(tipo_uso="print_agenda").count() == antes + 1)
checar("Arquivo que não é imagem: volta com aviso", c.post("/equipe/agenda/importar/print", data={"imagem": (io.BytesIO(b"%PDF"), "a.pdf")},
       content_type="multipart/form-data").status_code == 302)
checar("Sem login não usa", app.test_client().post("/equipe/agenda/importar/planilha").status_code in (302, 401))
print("TUDO OK")
