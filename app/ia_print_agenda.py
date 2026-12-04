"""Preencher o agendamento a partir de um PRINT da agenda de outro sistema
(pedido do Silvan, 2026-12-04; irmão de ia_print_paciente).

A IA só LÊ a imagem (paciente, exame, data, hora, médico - exatamente como
escrito). Quem casa o que foi lido com o que existe no MedIA é regra fixa, sem
IA e sem chute: paciente por CPF ou nome idêntico; exame por nome idêntico (ou
parecido, mas único, com aviso); médico por nome idêntico. O que não casar fica
em branco com um aviso - nunca é escolhido "o mais parecido" em silêncio.
Nada é gravado aqui: o formulário "Agendar exame" abre preenchido para conferência.
A lista de pacientes/exames do MedIA NÃO vai para a IA; só a imagem."""
import re
from datetime import date, datetime, timedelta

from app.faq_engine import normalizar

SISTEMA = (
    "Você lê prints da agenda de sistemas de clínicas e extrai os AGENDAMENTOS de exames. "
    "Responda SOMENTE com um JSON, sem texto fora dele."
)
PROMPT = """Leia a imagem (print de uma agenda/marcação de uma clínica) e extraia os agendamentos de exames.

Responda exatamente neste formato JSON:
{"agendamentos": [{"paciente": "...", "cpf": "...", "exame": "...", "data": "DD/MM/AAAA", "hora": "HH:MM", "medico": "..."}], "observacao": "..."}

REGRAS (siga todas):
- Copie SOMENTE o que está escrito na imagem. NUNCA invente, complete, adivinhe nem corrija. Se um dado não aparece ou não está legível, use null.
- "exame" é o procedimento/exame/serviço marcado, como está escrito (não o convênio, nem a sala).
- "data" e "hora": a data e o horário do agendamento. Se a tela mostra a data uma só vez no topo (agenda do dia), use-a em todos os horários dessa tela. Se o ano não aparece, devolva a data como está escrita (ex.: "05/12") - NÃO complete o ano.
- "cpf": só se aparecer, com 11 dígitos; RG, CNS (cartão SUS) e prontuário NÃO são CPF.
- "medico": só se o nome do profissional aparecer no agendamento.
- Liste todos os agendamentos visíveis, um por horário/paciente.
- Se a imagem não tiver agendamentos, devolva "agendamentos": [] e explique em "observacao"."""


def _data(texto):
    """DD/MM/AAAA (ou AAAA-MM-DD). DD/MM sem ano não é aceito: ano é chute."""
    texto = (texto or "").strip()
    for formato in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d/%m/%y"):
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            continue
    return None


def _hora(texto):
    m = re.fullmatch(r"\s*(\d{1,2})\s*[:hH]\s*(\d{2})?\s*", texto or "")
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    return (h, mi) if h < 24 and mi < 60 else None


def _digitos(v):
    return re.sub(r"\D", "", v or "")


def casar_agendamento(bruto, pacientes, exames, medicos=None, hoje=None):
    """Um agendamento lido pela IA -> ids/valores do formulário + avisos.
    `pacientes`: objetos com id/nome/cpf; `exames`: id/nome; `medicos`: id/nome (secretária).
    Regra fixa, sem IA."""
    hoje = hoje or date.today()
    avisos = []
    campos = {"paciente_id": "", "exame_id": "", "medico_id": "", "data_hora": ""}

    # --- paciente: CPF idêntico, senão nome idêntico e ÚNICO ---
    nome = str(bruto.get("paciente") or "").strip()
    cpf = _digitos(str(bruto.get("cpf") or ""))
    achado = None
    if len(cpf) == 11:
        por_cpf = [p for p in pacientes if _digitos(p.cpf) == cpf]
        if len(por_cpf) == 1:
            achado = por_cpf[0]
    if not achado and nome:
        igual = [p for p in pacientes if normalizar(p.nome) == normalizar(nome)]
        if len(igual) == 1:
            achado = igual[0]
        elif len(igual) > 1:
            avisos.append(f"Há mais de um paciente chamado \"{nome}\" - escolha o paciente certo.")
    if achado:
        campos["paciente_id"] = str(achado.id)
    elif not nome:
        avisos.append("Paciente não encontrado no print.")
    elif not any(a.startswith("Há mais de um paciente") for a in avisos):
        avisos.append(f"O paciente \"{nome}\" não está cadastrado no MedIA. Cadastre em Pacientes "
                      "(dá para usar \"Preencher por print\" lá) e volte aqui.")

    # --- exame: nome idêntico; senão contido, mas só se for um único ---
    texto_exame = str(bruto.get("exame") or "").strip()
    exame = None
    if texto_exame:
        n = normalizar(texto_exame)
        iguais = [e for e in exames if normalizar(e.nome) == n]
        if len(iguais) == 1:
            exame = iguais[0]
        elif not iguais and len(n) >= 4:
            parecidos = [e for e in exames if n in normalizar(e.nome) or normalizar(e.nome) in n]
            if len(parecidos) == 1:
                exame = parecidos[0]
                avisos.append(f"No print está \"{texto_exame}\"; escolhi \"{exame.nome}\" pelo nome parecido - confira.")
            elif len(parecidos) > 1:
                avisos.append(f"\"{texto_exame}\" combina com mais de um exame seu - escolha o exame certo.")
        if exame:
            campos["exame_id"] = str(exame.id)
        elif not any("combina com mais de um" in a for a in avisos):
            avisos.append(f"O exame \"{texto_exame}\" não existe entre os exames cadastrados - escolha o exame.")
    else:
        avisos.append("Exame não encontrado no print.")

    # --- médico (só quando o print traz o nome e ele casa exatamente) ---
    if medicos:
        nome_medico = str(bruto.get("medico") or "").strip()
        if nome_medico:
            n = normalizar(nome_medico.replace("Dr.", "").replace("Dra.", ""))
            iguais = [m for m in medicos if normalizar(m.nome.replace("Dr.", "").replace("Dra.", "")) == n]
            if len(iguais) == 1:
                campos["medico_id"] = str(iguais[0].id)
            else:
                avisos.append(f"Médico \"{nome_medico}\" do print não identificado - escolha o médico.")

    # --- data e hora ---
    texto_data = str(bruto.get("data") or "").strip()
    texto_hora = str(bruto.get("hora") or "").strip()
    data, hora = _data(texto_data), _hora(texto_hora)
    if not texto_data:
        avisos.append("Data não encontrada no print.")
    elif not data:
        avisos.append(f"A data \"{texto_data}\" do print não está completa (dia/mês/ano) - informe a data.")
    elif data < hoje:
        avisos.append("A data lida é anterior a hoje - confira com o print.")
    elif data > hoje + timedelta(days=730):
        avisos.append("A data lida está muito distante - confira com o print.")
    if not texto_hora:
        avisos.append("Horário não encontrado no print.")
    elif not hora:
        avisos.append(f"O horário \"{texto_hora}\" não foi entendido - informe o horário.")
    if data and hora:
        campos["data_hora"] = f"{data.isoformat()}T{hora[0]:02d}:{hora[1]:02d}"

    resumo = " - ".join(x for x in [nome, texto_exame, f"{texto_data} {texto_hora}".strip()] if x)
    return {**campos, "avisos": avisos, "resumo": resumo}
