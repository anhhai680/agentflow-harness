import { hello } from "toy-greet";

const API = "https://lib.example";
const id = 1;
fetch(`${API}/v1/users/${id}`);
fetch("/invoices");

console.log(hello("web"));
