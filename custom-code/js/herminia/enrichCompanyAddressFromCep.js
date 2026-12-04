// Enrich a Company's address from its Brazilian CEP via Brasil API.
// HubSpot workflow custom code action, Node 24, CommonJS (sem "type": "module").
//
// Handler contract: exports.main = async (event) => ({ outputFields: {...} })
//
// Input field (mapeado na UI do HubSpot para a propriedade de CEP da Empresa):
//   cep
// Output fields (mapeados na UI para as propriedades de endereço da Empresa):
//   address   -> logradouro
//   address2  -> bairro
//   city      -> cidade
//   state     -> UF (sigla, ex.: "SP")
//   zip       -> CEP normalizado (só dígitos)
//   country   -> "BR"

const BRASIL_API_CEP_URL = 'https://brasilapi.com.br/api/cep/v1/';

function normalizeCep(rawCep) {
  if (rawCep == null) return '';
  return String(rawCep).replace(/\D/g, '');
}

async function fetchCepData(cep) {
  const response = await fetch(`${BRASIL_API_CEP_URL}${cep}`);
  if (response.status === 404) return null;
  if (!response.ok) {
    throw new Error(`Brasil API respondeu ${response.status} para o CEP ${cep}`);
  }
  return response.json();
}

exports.main = async (event) => {
  const inputFields = (event && event.inputFields) || {};
  const cep = normalizeCep(inputFields.cep);

  if (!cep) {
    return { outputFields: {} };
  }
  if (!/^\d{8}$/.test(cep)) {
    throw new Error(`CEP inválido: ${inputFields.cep}`);
  }

  const data = await fetchCepData(cep);
  if (!data) {
    return { outputFields: {} };
  }

  return {
    outputFields: {
      address: data.street || '',
      address2: data.neighborhood || '',
      city: data.city || '',
      state: data.state || '',
      zip: data.cep || cep,
      country: 'BR',
    },
  };
};
