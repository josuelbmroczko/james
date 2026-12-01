/**
 * Liga a planilha "James - listas, lembretes e anotações" ao James.
 *
 * Como instalar (uma vez):
 *  1. Na planilha: Extensões > Apps Script. Apague o que estiver lá e cole este código.
 *  2. Troque TOKEN abaixo pelo token que o Gerenciador do James mostra (aba Sistema).
 *  3. Salve (ícone de disquete).
 *  4. Implantar > Nova implantação > tipo "App da Web":
 *       Executar como: Eu  |  Quem pode acessar: Qualquer pessoa
 *     Autorize com sua conta Google quando pedir.
 *  5. Copie a URL do app da Web (termina em /exec) e cole no Gerenciador do James.
 *
 * O token impede que outra pessoa leia ou mude a planilha pela URL.
 */
const TOKEN = 'COLE_O_TOKEN_AQUI';

const ABAS = {
  itens:     { nome: 'Listas',     cols: ['lista', 'texto', 'feito', 'quantidade', 'obs', 'criado', 'atualizado', 'id'] },
  lembretes: { nome: 'Lembretes',  cols: ['texto', 'quando', 'repetir', 'tipo', 'ativo', 'atualizado', 'id'] },
  notas:     { nome: 'Anotações',  cols: ['texto', 'criado', 'atualizado', 'id'] },
  lancamentos: { nome: 'Gastos e entradas', cols: ['data', 'tipo', 'valor', 'categoria', 'descricao', 'forma', 'atualizado', 'id'] },
  contas:    { nome: 'Contas a pagar', cols: ['descricao', 'valor', 'vencimento', 'repetir', 'paga', 'categoria', 'atualizado', 'id'] },
  orcamento: { nome: 'Orçamento', cols: ['categoria', 'limite', 'atualizado', 'id'] },
};
const DATAS = ['quando', 'criado', 'atualizado', 'data', 'vencimento'];

function fuso_() { return SpreadsheetApp.getActive().getSpreadsheetTimeZone(); }
function json_(obj) { return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON); }
function fmt_(v) { return (v instanceof Date) ? Utilities.formatDate(v, fuso_(), 'yyyy-MM-dd HH:mm:ss') : v; }
function aba_(t) { return SpreadsheetApp.getActive().getSheetByName(ABAS[t].nome); }

function valor_(col, v) {
  if (DATAS.indexOf(col) >= 0 && typeof v === 'string' && /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}/.test(v)) {
    return Utilities.parseDate(v.replace('T', ' ').slice(0, 19).padEnd(19, ':00').slice(0, 19), fuso_(), 'yyyy-MM-dd HH:mm:ss');
  }
  return v;
}

/** Linha nova digitada à mão: completa ID, data e valores padrão. */
function completar_(t, sh, linha, valores) {
  const cfg = ABAS[t], c = n => cfg.cols.indexOf(n);
  const agora = new Date();
  if (!valores[c('id')]) { valores[c('id')] = Utilities.getUuid(); sh.getRange(linha, c('id') + 1).setValue(valores[c('id')]); }
  if (!valores[c('atualizado')]) { valores[c('atualizado')] = agora; sh.getRange(linha, c('atualizado') + 1).setValue(agora); }
  if (c('criado') >= 0 && !valores[c('criado')]) { valores[c('criado')] = agora; sh.getRange(linha, c('criado') + 1).setValue(agora); }
  if (t === 'lancamentos') {
    if (!valores[c('data')]) { valores[c('data')] = agora; sh.getRange(linha, c('data') + 1).setValue(agora); }
    if (!valores[c('tipo')]) { valores[c('tipo')] = 'saida'; sh.getRange(linha, c('tipo') + 1).setValue('saida'); }
  }
  if (t === 'contas' && !valores[c('repetir')]) { valores[c('repetir')] = 'nao'; sh.getRange(linha, c('repetir') + 1).setValue('nao'); }
  if (t === 'lembretes') {
    if (!valores[c('repetir')]) { valores[c('repetir')] = 'nao'; sh.getRange(linha, c('repetir') + 1).setValue('nao'); }
    if (!valores[c('tipo')]) { valores[c('tipo')] = 'lembrete'; sh.getRange(linha, c('tipo') + 1).setValue('lembrete'); }
  }
}

function ler_(t) {
  const cfg = ABAS[t], sh = aba_(t), n = sh.getLastRow();
  if (n < 2) return [];
  const vals = sh.getRange(2, 1, n - 1, cfg.cols.length).getValues();
  const saida = [];
  vals.forEach(function (v, i) {
    if (String(v[0]).trim() === '' && String(v[1]).trim() === '') return;
    if (!v[cfg.cols.indexOf('id')] || !v[cfg.cols.indexOf('atualizado')]) completar_(t, sh, i + 2, v);
    const o = {};
    cfg.cols.forEach(function (col, j) { o[col] = fmt_(v[j]); });
    saida.push(o);
  });
  return saida;
}

function tudo_() {
  const saida = { agora: fmt_(new Date()) };
  Object.keys(ABAS).forEach(function (t) { saida[t] = aba_(t) ? ler_(t) : []; });
  return saida;
}

function doGet(e) {
  if (!e || !e.parameter || e.parameter.token !== TOKEN) return json_({ erro: 'token inválido' });
  return json_({ ok: true, dados: tudo_() });
}

function doPost(e) {
  let d;
  try { d = JSON.parse(e.postData.contents); } catch (x) { return json_({ erro: 'json inválido' }); }
  if (d.token !== TOKEN) return json_({ erro: 'token inválido' });
  const trava = LockService.getScriptLock();
  trava.waitLock(20000);
  try {
    Object.keys(ABAS).forEach(function (t) {
      const cfg = ABAS[t], sh = aba_(t), colId = cfg.cols.indexOf('id') + 1;
      if (!sh) return;
      const n = sh.getLastRow();
      const ids = n >= 2 ? sh.getRange(2, colId, n - 1, 1).getValues().map(function (r) { return String(r[0]); }) : [];
      const apagar = (d.apagar || {})[t] || [];
      for (let i = ids.length - 1; i >= 0; i--) {
        if (apagar.indexOf(ids[i]) >= 0) { sh.deleteRow(i + 2); ids.splice(i, 1); }
      }
      ((d.salvar || {})[t] || []).forEach(function (o) {
        const i = ids.indexOf(String(o.id));
        if (i < 0) {
          sh.appendRow(cfg.cols.map(function (col) { return col in o ? valor_(col, o[col]) : ''; }));
          ids.push(String(o.id));
        } else {
          cfg.cols.forEach(function (col, j) { if (col in o) sh.getRange(i + 2, j + 1).setValue(valor_(col, o[col])); });
        }
      });
    });
  } finally {
    trava.releaseLock();
  }
  return json_({ ok: true, dados: tudo_() });
}

/** Quando você edita uma linha na mão, marca a hora (é assim que o James sabe o que mudou). */
function onEdit(e) {
  const sh = e.range.getSheet();
  const t = Object.keys(ABAS).filter(function (k) { return ABAS[k].nome === sh.getName(); })[0];
  if (!t) return;
  const cfg = ABAS[t], colAt = cfg.cols.indexOf('atualizado') + 1, colId = cfg.cols.indexOf('id') + 1;
  if (e.range.getColumn() >= colAt) return;  // mexeram nas colunas automáticas
  const r0 = Math.max(2, e.range.getRow()), r1 = e.range.getRow() + e.range.getNumRows() - 1;
  for (let r = r0; r <= r1; r++) {
    const v = sh.getRange(r, 1, 1, cfg.cols.length).getValues()[0];
    if (String(v[0]).trim() === '' && String(v[1]).trim() === '') continue;
    sh.getRange(r, colAt).setValue(new Date());
    if (!v[colId - 1]) {
      completar_(t, sh, r, v);
      if (t === 'lembretes' && v[cfg.cols.indexOf('ativo')] !== true) sh.getRange(r, cfg.cols.indexOf('ativo') + 1).setValue(true);
    }
  }
}
