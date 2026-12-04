"""Importar vários pacientes: planilha e print de lista (2026-12-04)."""
import io
import json
from types import SimpleNamespace
from unittest.mock import patch

from openpyxl import Workbook

from app import create_app, db
from app.models import ChamadaIA, Grupo, Paciente
from app.pacientes_importacao import ErroImportacao, ler_planilha, modelo_xlsx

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
lidas = ler_planilha(modelo_xlsx(), "m.xlsx")
checar("Planilha padrão tem 1 exemplo lido", len(lidas) == 1 and lidas[0]["cpf"] == "529.982.247-25")
lidas = ler_planilha(xlsx([["Paciente", "CPF", "Celular", "Nascimento"], ["Ana", 52998224725, 27999991234, "05/03/1980"], ["Zé", 5299822472, None, None]]), "a.xlsx")
checar("Apelidos de coluna e números do Excel", lidas[0]["telefone"] == "27999991234" and lidas[0]["cpf"] == "52998224725")
checar("CPF numérico sem o zero é completado a 11 dígitos", lidas[1]["cpf"] == "05299822472")
csv = "Nome;CPF;Telefone;Data de nascimento\nBia;529.982.247-25;(27) 98888-7777;01/02/1990\n".encode("latin-1")
checar("CSV com ponto e vírgula", ler_planilha(csv, "x.csv")[0]["nome"] == "Bia")
for ruim, nome in [(xlsx([["Nome", "Telefone"], ["a", "b"]]), "a.xlsx"), (b"x", "a.txt")]:
    try:
        ler_planilha(ruim, nome)
        checar("Cabeçalho/arquivo inválido é recusado", False)
    except ErroImportacao:
        pass
checar("Cabeçalho/arquivo inválido é recusado", True)

# ---------- rotas ----------
c = app.test_client()
c.post("/login", data={"email": "secretaria@clinicavitoria.com", "senha": "123456"})
with app.app_context():
    grupo_id = Grupo.query.filter_by(nome="Clínica Vitória").first().id
c.post("/equipe/clinica", data={"clinica_id": str(grupo_id)}, follow_redirects=True)
html = c.get("/equipe/pacientes").get_data(as_text=True)
checar("Botão 'Importar vários' e janela na lista", "Importar vários" in html and "pacientes/importar/planilha" in html and "pacientes/importar/print" in html)
checar("Baixar planilha padrão", c.get("/equipe/pacientes/importar/modelo").status_code == 200)

with app.app_context():
    total_antes = Paciente.query.count()
    existente = Paciente.query.filter(Paciente.nome == "João Pereira").first()
    existente.cpf = "123.456.780-62"  # o do seed é inválido; este é válido
    db.session.commit()
    cpf_existente = existente.cpf

linhas = [
    ["Nome", "CPF", "Telefone", "Data de nascimento"],
    ["carla dias", "529.982.247-25", "(27) 99999-1111", "05/03/1980"],      # ok
    ["Diogo Lima", "111.444.777-35", "27988882222", "10/10/1975"],           # ok
    ["CPF Ruim", "123.456.789-00", "27977773333", "01/01/1990"],              # cpf inválido
    ["Sem Fone", "390.533.447-05", "", "01/01/1990"],                         # falta telefone
    ["Repetida", "529.982.247-25", "27966664444", "02/02/1992"],              # cpf repetido na lista
    ["Já Aqui", cpf_existente, "27955555555", "03/03/1993"],                  # já cadastrado
    ["Data Ruim", "168.995.350-09", "27944446666", "31/02/1990"],             # data inválida
]
r = c.post("/equipe/pacientes/importar/planilha", data={"arquivo": (io.BytesIO(xlsx(linhas)), "p.xlsx")}, content_type="multipart/form-data")
h = r.get_data(as_text=True)
checar("Conferência: 2 prontos de 7 e problemas explicados", r.status_code == 200 and "2 de 7" in h and "CPF inválido" in h
       and "Falta o telefone" in h and "CPF repetido na lista" in h and "Já é paciente" in h and "Data de nascimento inválida" in h)
checar("Conferência mostra nome formatado e telefone com máscara", "Carla Dias" in h and "(27) 98888-2222" in h)
with app.app_context():
    checar("Nada gravado antes de confirmar", Paciente.query.count() == total_antes)

# confirmar: marca as 2 prontas + a "Sem Fone" corrigida na tela; deixa o resto de fora
form = {"marcar": ["0", "1", "3"]}
dados = [("Carla Dias", "529.982.247-25", "(27) 99999-1111", "05/03/1980"), ("Diogo Lima", "111.444.777-35", "(27) 98888-2222", "10/10/1975"),
         (None,) * 4, ("Sem Fone", "390.533.447-05", "", "01/01/1990")]
for i, d in enumerate(dados):
    if d[0]:
        form.update({f"nome_{i}": d[0], f"cpf_{i}": d[1], f"telefone_{i}": d[2], f"data_nascimento_{i}": d[3]})
r = c.post("/equipe/pacientes/importar/confirmar", data=form)
h = r.get_data(as_text=True)
checar("Grava as válidas e devolve para correção só a que ainda tem problema",
       r.status_code == 200 and "2 paciente(s) importado(s)" in h and "Falta o telefone" in h and "Sem Fone" in h)
with app.app_context():
    checar("2 pacientes novos gravados e visíveis no escopo", Paciente.query.count() == total_antes + 2
           and Paciente.query.filter_by(cpf="529.982.247-25").count() == 1)
# corrige o telefone e confirma de novo
r = c.post("/equipe/pacientes/importar/confirmar", data={"marcar": ["0"], "nome_0": "Sem Fone", "cpf_0": "390.533.447-05",
                                                      "telefone_0": "(27) 93333-0000", "data_nascimento_0": "01/01/1990"})
checar("Corrigida, entra e volta para a lista", r.status_code == 302)
# repetir a importação não duplica
r = c.post("/equipe/pacientes/importar/confirmar", data={"marcar": ["0"], "nome_0": "Carla Dias", "cpf_0": "529.982.247-25",
                                                      "telefone_0": "(27) 99999-1111", "data_nascimento_0": "05/03/1980"})
checar("Mesmo CPF de novo: não duplica", r.status_code == 200 and "Já é paciente" in r.get_data(as_text=True))
with app.app_context():
    checar("Total final = +3", Paciente.query.count() == total_antes + 3)
checar("Nada marcado: volta com aviso", c.post("/equipe/pacientes/importar/confirmar", data={}).status_code == 302)

# ---------- print de lista ----------
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50
resposta = json.dumps({"pacientes": [
    {"nome": "ELOÁ MARTINS", "cpf": "935.411.347-80", "data_nascimento": "12/04/1988", "telefone": "(27) 99876-5432"},
    {"nome": "Fábio Reis", "cpf": None, "data_nascimento": "1/1/1970", "telefone": None}], "observacao": ""})
uso = SimpleNamespace(texto=resposta, modelo="g", entrada=500, saida=60, provedor="Gemini")
with app.app_context():
    antes = ChamadaIA.query.filter_by(tipo_uso="print_paciente").count()
with patch("app.ia_print_paciente._clientes", return_value={"Claude": lambda: None, "ChatGPT": lambda: None, "Gemini": lambda: object()}), \
     patch("app.ia_print_paciente._chamar_com_imagem", return_value=uso):
    r = c.post("/equipe/pacientes/importar/print", data={"imagem": (io.BytesIO(PNG), "l.png")}, content_type="multipart/form-data")
h = r.get_data(as_text=True)
checar("Print de lista: 2 linhas na conferência, a sem CPF com problema", r.status_code == 200 and "Eloá Martins" in h and "Fábio Reis" in h
       and "Falta o CPF" in h and "confira cada linha" in h)
with app.app_context():
    checar("Custo da leitura registrado", ChamadaIA.query.filter_by(tipo_uso="print_paciente").count() == antes + 1)
checar("Arquivo que não é imagem: volta com aviso", c.post("/equipe/pacientes/importar/print", data={"imagem": (io.BytesIO(b"%PDF"), "a.pdf")},
       content_type="multipart/form-data").status_code == 302)
checar("Sem login não usa", app.test_client().post("/equipe/pacientes/importar/planilha").status_code in (302, 401))
print("TUDO OK")
