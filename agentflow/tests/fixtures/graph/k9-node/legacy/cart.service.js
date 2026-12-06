const { Cart } = require("./cart.model");

class CartService {
  constructor() {
    this.items = [];
  }

  addItem(sku) {
    this.items.push(sku);
    return Cart.insertMany([{ sku }]);
  }

  count() {
    return this.items.length;
  }
}

module.exports = { CartService };
