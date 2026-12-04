"""Importar vários agendamentos de uma vez (pedido do Silvan, 2026-12-04).

Mesmo modelo da importação de pacientes: planilha Excel/CSV (sem IA) ou print
de uma agenda (IA lê), ambos caindo numa tela de conferência editável; nada é
gravado antes de a secretária confirmar. Aqui só se LÊ a planilha; o casamento com
pacientes/exames/médicos (ia_print_agenda.casar_agendamento) e a gravação ficam
em routes_medico."""
import io
from datetime import date, datetime

from app.faq_engine import normalizar
from app.pacientes_importacao import ErroImportacao, MAX_BYTES, MAX_LINHAS, _linhas_do_arquivo

_NOMES_COLUNA = {
    "paciente": ("paciente", "nome", "nome do paciente"),
    "cpf": ("cpf",),
    "exame": ("exame", "procedimento", "servico", "exame procedimento"),
    "data": ("data", "data do exame", "data e hora", "data hora", "dia", "data do agendamento"),
    "hora": ("hora", "horario", "hora do exame", "hora do agendamento"),
    "medico": ("medico", "medica", "profissional", "medico responsavel"),
    "observacoes": ("observacoes", "observacao", "obs"),
}


def _texto(valor):
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    return str(valor).strip()


def ler_planilha(conteudo, nome):
    """Devolve [{linha, paciente, cpf, exame, data, hora, medico, observacoes}] (textos, como vieram).
    Cabeçalho obrigatório: Exame, Data e (Paciente ou CPF). Célula de data/hora do Excel é aceita."""
    if len(conteudo) > MAX_BYTES:
        raise ErroImportacao("Arquivo grande demais (máximo 2 MB).")
    linhas = _linhas_do_arquivo(conteudo, nome)
    if not linhas:
        raise ErroImportacao("O arquivo está vazio.")
    cabecalho = [normalizar(str(c or "")) for c in linhas[0]]
    colunas = {}
    for campo, apelidos in _NOMES_COLUNA.items():
        for i, c in enumerate(cabecalho):
            if c in apelidos:
                colunas[campo] = i
                break
    if "exame" not in colunas or "data" not in colunas or not ("paciente" in colunas or "cpf" in colunas):
        raise ErroImportacao("A primeira linha precisa ter as colunas 'Paciente' (ou 'CPF'), 'Exame', 'Data' e 'Hora'.")

    def bruto(linha, campo):
        i = colunas.get(campo)
        return linha[i] if i is not None and i < len(linha) else None

    itens = []
    for n, linha in enumerate(linhas[1:], start=2):
        data_bruta, hora_bruta = bruto(linha, "data"), bruto(linha, "hora")
        data, hora = _texto(data_bruta), _texto(hora_bruta)
        if isinstance(data_bruta, (datetime, date)):
            data = data_bruta.strftime("%d/%m/%Y")
            if isinstance(data_bruta, datetime) and (data_bruta.hour or data_bruta.minute) and not hora:
                hora = data_bruta.strftime("%H:%M")
        if hasattr(hora_bruta, "hour") and not isinstance(hora_bruta, date):
            hora = f"{hora_bruta.hour:02d}:{hora_bruta.minute:02d}"
        elif isinstance(hora_bruta, datetime):
            hora = hora_bruta.strftime("%H:%M")
        item = {"linha": n, "paciente": _texto(bruto(linha, "paciente")), "cpf": _texto(bruto(linha, "cpf")),
                "exame": _texto(bruto(linha, "exame")), "data": data, "hora": hora,
                "medico": _texto(bruto(linha, "medico")), "observacoes": _texto(bruto(linha, "observacoes"))[:500]}
        if any(item[c] for c in ("paciente", "cpf", "exame", "data", "hora")):
            itens.append(item)
    if not itens:
        raise ErroImportacao("Nenhuma linha preenchida abaixo do cabeçalho.")
    if len(itens) > MAX_LINHAS:
        raise ErroImportacao(f"Máximo de {MAX_LINHAS} linhas por importação (o arquivo tem {len(itens)}).")
    return itens


def modelo_xlsx():
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Agendamentos"
    ws.append(["Paciente", "CPF", "Exame", "Data", "Hora", "Médico", "Observações"])
    ws.append(["Maria da Silva (exemplo - apague)", "529.982.247-25", "Colonoscopia", "10/12/2030", "08:30", "", ""])
    for coluna, largura in zip("ABCDEFG", (36, 18, 30, 14, 10, 28, 30)):
        ws.column_dimensions[coluna].width = largura
    for linha in ws.iter_rows(min_row=2, max_col=7):
        for c in (linha[1], linha[3], linha[4]):
            c.number_format = "@"  # texto: o Excel não muda o CPF, a data nem a hora
    saida = io.BytesIO()
    wb.save(saida)
    return saida.getvalue()
