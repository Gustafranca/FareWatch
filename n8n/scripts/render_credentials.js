// Prints n8n credential JSON built from environment variables (the .env file).
// n8n encrypts `data` with N8N_ENCRYPTION_KEY on import. Nothing here is ever written to the repo.
const env = process.env;
const creds = [
  { id: 'FwPostgres000001', name: 'FareWatch Postgres', type: 'postgres',
    data: { host: 'timescaledb', port: 5432, database: env.POSTGRES_DB, user: env.POSTGRES_USER, password: env.POSTGRES_PASSWORD, ssl: 'disable' } },
  { id: 'FwKafka000000001', name: 'FareWatch Redpanda', type: 'kafka',
    data: { clientId: 'farewatch-n8n', brokers: 'redpanda:9092', ssl: false, authentication: false } },
  { id: 'FwSerpApi0000001', name: 'SerpApi (query api_key)', type: 'httpQueryAuth',
    data: { name: 'api_key', value: env.SERPAPI_API_KEY || '' } },
  { id: 'FwTravelpay00001', name: 'Travelpayouts (X-Access-Token)', type: 'httpHeaderAuth',
    data: { name: 'X-Access-Token', value: env.TRAVELPAYOUTS_TOKEN || '' } },
  { id: 'FwDuffel00000001', name: 'Duffel (Bearer, test mode)', type: 'httpHeaderAuth',
    data: { name: 'Authorization', value: env.DUFFEL_ACCESS_TOKEN ? `Bearer ${env.DUFFEL_ACCESS_TOKEN}` : '' } },
  { id: 'FwAnthropic00001', name: 'Anthropic', type: 'anthropicApi',
    data: { apiKey: env.ANTHROPIC_API_KEY || '' } },
  // Google AI Studio key (free tier available). https://ai.google.dev/gemini-api/docs/api-key
  { id: 'FwGemini00000001', name: 'Google Gemini', type: 'googlePalmApi',
    data: { host: 'https://generativelanguage.googleapis.com', apiKey: env.GEMINI_API_KEY || '' } },
];
process.stdout.write(JSON.stringify(creds));
