const express = require("express");
const { CartsController } = require("./carts.controller");

const router = express.Router();
const ctrl = new CartsController();

router.post("/:cartId/items", ctrl.add);
router.get("/:cartId", ctrl.show);

module.exports = router;
