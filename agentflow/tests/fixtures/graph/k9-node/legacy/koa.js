const Router = require("@koa/router");

const router = new Router({ prefix: "/v2/carts" });

router.get("/:cartId/total", async (ctx) => { ctx.body = 0; });

module.exports = router;
