import { hello } from "toy-greet";

const API = "https://lib.example";
const id = 1;
fetch(`${API}/users/${id}`);
fetch("/invoices");

console.log(hello("web"));
