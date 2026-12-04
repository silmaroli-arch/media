"""Preencher o agendamento por print da agenda (2026-12-04)."""
import io
import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from app import create_app, db
from app.ia_print_agenda import casar_agendamento
from app.models import Agendamento, ChamadaIA, Exame, Grupo, Paciente

app = create_app()
app.config["WTF_CSRF_ENABLED"] = False


def checar(nome, condicao):
    print(f"[{'OK' if condicao else 'FALHOU'}] {nome}")
    assert condicao, nome


P = lambda i, nome, cpf="": SimpleNamespace(id=i, nome=nome, cpf=cpf)
pacientes = [P(1, "Maria da Silva", "529.982.247-25"), P(2, "João Pereira"), P(3, "Ana Souza"), P(4, "ana souza")]
exames = [SimpleNamespace(id=10, nome="Colonoscopia"), SimpleNamespace(id=11, nome="Ressonância de Joelho"),
          SimpleNamespace(id=12, nome="Ressonância de Ombro")]
medicos = [SimpleNamespace(id=20, nome="Dr. Carlos Lima")]
hoje = date(2026, 12, 4)
futuro = "10/12/2026"

# ---------- regras fixas ----------
r = casar_agendamento({"paciente": "MARIA DA SILVA", "exame": "colonoscopia", "data": futuro, "hora": "08:30", "medico": "Carlos Lima"},
                      pacientes, exames, medicos, hoje)
checar("Tudo casa por nome idêntico (sem acento/caixa) e sem avisos",
       (r["paciente_id"], r["exame_id"], r["medico_id"], r["data_hora"], r["avisos"]) == ("1", "10", "20", "2026-12-10T08:30", []))
r = casar_agendamento({"paciente": "Outro Nome", "cpf": "52998224725", "exame": "Colonoscopia", "data": futuro, "hora": "9h"}, pacientes, exames, None, hoje)
checar("Paciente casa por CPF e hora '9h' é entendida", r["paciente_id"] == "1" and r["data_hora"] == "2026-12-10T09:00")
r = casar_agendamento({"paciente": "Pedro Inexistente", "exame": "Colonoscopia", "data": futuro, "hora": "08:30"}, pacientes, exames, None, hoje)
checar("Paciente não cadastrado: fica em branco com aviso", r["paciente_id"] == "" and "não está cadastrado" in r["avisos"][0])
r = casar_agendamento({"paciente": "Ana Souza", "exame": "Colonoscopia", "data": futuro, "hora": "08:30"}, pacientes, exames, None, hoje)
checar("Dois pacientes com o mesmo nome: não escolhe", r["paciente_id"] == "" and "mais de um paciente" in r["avisos"][0])
r = casar_agendamento({"paciente": "João Pereira", "exame": "Colono", "data": futuro, "hora": "08:30"}, pacientes, exames, None, hoje)
checar("Exame parecido e único: escolhe com aviso", r["exame_id"] == "10" and any("parecido" in a for a in r["avisos"]))
r = casar_agendamento({"paciente": "João Pereira", "exame": "Ressonância", "data": futuro, "hora": "08:30"}, pacientes, exames, None, hoje)
checar("Exame que combina com dois: não escolhe", r["exame_id"] == "" and any("mais de um exame" in a for a in r["avisos"]))
r = casar_agendamento({"paciente": "João Pereira", "exame": "Tomografia", "data": futuro, "hora": "08:30"}, pacientes, exames, None, hoje)
checar("Exame inexistente: em branco com aviso", r["exame_id"] == "" and any("não existe" in a for a in r["avisos"]))
r = casar_agendamento({"paciente": "João Pereira", "exame": "Colonoscopia", "data": "10/12", "hora": "08:30"}, pacientes, exames, None, hoje)
checar("Data sem ano não é completada (nada de chute)", r["data_hora"] == "" and any("completa" in a for a in r["avisos"]))
r = casar_agendamento({"paciente": "João Pereira", "exame": "Colonoscopia", "data": "01/12/2026", "hora": "25:00"}, pacientes, exames, None, hoje)
checar("Data passada e hora inválida avisam", r["data_hora"] == "" and len(r["avisos"]) == 2)
r = casar_agendamento({"medico": "Fulano"}, pacientes, exames, medicos, hoje)
checar("Médico não identificado avisa; vazio avisa tudo", r["medico_id"] == "" and any("Médico" in a for a in r["avisos"]) and len(r["avisos"]) >= 5)

# ---------- rota ----------
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50
c = app.test_client()
c.post("/login", data={"email": "secretaria@clinicavitoria.com", "senha": "123456"})
with app.app_context():
    grupo_id = Grupo.query.filter_by(nome="Clínica Vitória").first().id
c.post("/equipe/clinica", data={"clinica_id": str(grupo_id)}, follow_redirects=True)
html = c.get("/equipe/medico-agenda").get_data(as_text=True)
checar("Botão 'Preencher por print' na janela Agendar exame", "printAgenda" in html and "/equipe/agenda/novo/print" in html)


def enviar(conteudo, nome="print.png"):
    return c.post("/equipe/agenda/novo/print", data={"imagem": (io.BytesIO(conteudo), nome)}, content_type="multipart/form-data")


checar("Sem imagem: 400", c.post("/equipe/agenda/novo/print").status_code == 400)
checar("Arquivo que não é imagem: 400", enviar(b"%PDF-1.4 abc", "a.pdf").status_code == 400)

with app.app_context():
    pac = Paciente.query.filter(Paciente.nome == "João Pereira").first()
    exame = Exame.query.filter(Exame.associado.is_(True)).first()
    nome_pac, nome_exame = pac.nome, exame.nome
    pac_id = str(pac.id)
    antes = ChamadaIA.query.filter_by(tipo_uso="print_agenda").count()
    ags_antes = Agendamento.query.count()
amanha = (date.today() + timedelta(days=3)).strftime("%d/%m/%Y")
resposta = json.dumps({"agendamentos": [
    {"paciente": nome_pac.upper(), "exame": nome_exame, "data": amanha, "hora": "10:15", "medico": None},
    {"paciente": "Fulana Que Não Existe", "exame": "Exame Inventado", "data": None, "hora": None}], "observacao": ""})
uso = SimpleNamespace(texto=resposta, modelo="gemini-x", entrada=900, saida=70, provedor="Gemini")
with patch("app.ia_print_paciente._clientes", return_value={"Claude": lambda: None, "ChatGPT": lambda: None, "Gemini": lambda: object()}), \
     patch("app.ia_print_paciente._chamar_com_imagem", return_value=uso) as chamada:
    r = enviar(PNG)
d = r.get_json()
checar("Lê o print e devolve os 2 agendamentos casados", r.status_code == 200 and d["ok"] and len(d["agendamentos"]) == 2)
primeiro, segundo = d["agendamentos"]
checar("1º: paciente e exame do MedIA, data e hora prontas", primeiro["paciente_id"] == pac_id and primeiro["exame_id"] != ""
       and primeiro["data_hora"].endswith("T10:15"))
checar("2º: nada casa, tudo em branco com avisos (sem chute)", segundo["paciente_id"] == "" and segundo["exame_id"] == ""
       and segundo["data_hora"] == "" and len(segundo["avisos"]) >= 3)
checar("O prompt de agenda é usado (não o de paciente)", "agendamentos" in chamada.call_args.args[4])
with app.app_context():
    checar("Custo registrado como print_agenda", ChamadaIA.query.filter_by(tipo_uso="print_agenda").count() == antes + 1)
    checar("Nada é gravado: nenhum agendamento criado", Agendamento.query.count() == ags_antes)

with patch("app.ia_print_paciente._clientes", return_value={"Claude": lambda: object(), "ChatGPT": lambda: object(), "Gemini": lambda: object()}), \
     patch("app.ia_print_paciente._chamar_com_imagem", return_value=SimpleNamespace(
         texto='{"agendamentos": [], "observacao": "é uma tela de cadastro"}', modelo="m", entrada=1, saida=1, provedor="Gemini")):
    d = enviar(PNG).get_json()
checar("Print sem agendamento: mensagem clara", not d["ok"] and "Não encontrei agendamentos" in d["erro"])
checar("Sem login não usa", app.test_client().post("/equipe/agenda/novo/print").status_code in (302, 401))
print("TUDO OK")
