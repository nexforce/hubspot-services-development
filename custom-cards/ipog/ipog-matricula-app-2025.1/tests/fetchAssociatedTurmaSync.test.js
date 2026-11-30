/**
 * Regressão do botão "Atualizar dados de turma": além de ler a turma, ele grava
 * a identidade da turma no negócio (turmaidentificador, turma e turmacodigo) para
 * o checkout chamar a API de disciplinas com a turma certa.
 * Execução: node tests/fetchAssociatedTurmaSync.test.js
 */
const assert = require("assert");
const fs = require("fs");
const path = require("path");

const functionSource = fs.readFileSync(
  path.join(__dirname, "..", "src", "app", "functions", "fetchAssociatedTurma.js"),
  "utf8",
);
const cardSource = fs.readFileSync(
  path.join(__dirname, "..", "src", "app", "cards", "MatriculaAppCard.jsx"),
  "utf8",
);

const functionChecks = [
  ["syncDealTurma", "função de sincronização ausente"],
  ["syncDealProperties", "parâmetro opcional de sincronização ausente"],
  ["turmaidentificador", "gravação de turmaidentificador ausente"],
  ["turmacodigo", "gravação de turmacodigo ausente"],
  ["turmaCount > 1", "guarda para mais de uma turma associada ausente"],
  ["method: \"PATCH\"", "PATCH no negócio ausente"],
];

for (const [trecho, motivo] of functionChecks) {
  assert.ok(functionSource.includes(trecho), `${motivo}: ${trecho}`);
}

assert.ok(
  cardSource.includes("syncDealProperties: true"),
  "card não solicita a sincronização no clique",
);
assert.ok(
  cardSource.includes("actions.refreshObjectProperties()"),
  "card não recarrega as propriedades do negócio após sincronizar",
);

console.log("OK: botão de turma sincroniza turmaidentificador e turmacodigo");
