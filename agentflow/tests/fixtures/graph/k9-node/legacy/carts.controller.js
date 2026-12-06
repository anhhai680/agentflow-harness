class CartsController {
  constructor(svc) {
    this.svc = svc;
  }

  add = (req, res) => {
    this.svc.addItem(req.body.sku);
    res.sendStatus(201);
  };

  show(req, res) {
    res.json({ id: req.params.cartId });
  }
}

module.exports = { CartsController };
