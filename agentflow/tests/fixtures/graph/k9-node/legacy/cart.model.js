const mongoose = require("mongoose");

const schema = new mongoose.Schema({ sku: String });
const Cart = mongoose.model("Cart", schema);

module.exports = { Cart };
