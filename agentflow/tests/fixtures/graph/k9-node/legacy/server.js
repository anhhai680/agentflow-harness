const express = require("express");
const { CartService } = require("./cart.service");
const carts = require("./carts.routes");

const app = express();
const svc = new CartService();

app.use("/api/carts", carts);
app.get("/health", (req, res) => { res.json({ carts: svc.count() }); });
app.listen(3000);
