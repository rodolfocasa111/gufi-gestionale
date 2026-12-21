// Indirizzo del server dell'app. Non è una chiave: può stare nel codice pubblico.
const SERVER = ["localhost", "127.0.0.1"].includes(location.hostname)
  ? "http://localhost:8000"
  : "https://sgrawiiemiibcwgdehxe.supabase.co/functions/v1/app-operatori";
