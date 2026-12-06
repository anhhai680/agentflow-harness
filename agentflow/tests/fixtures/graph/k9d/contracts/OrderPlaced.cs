namespace Orders.Contracts;

public record OrderPlaced(Guid OrderId);

public record ShipOrder(Guid OrderId);
