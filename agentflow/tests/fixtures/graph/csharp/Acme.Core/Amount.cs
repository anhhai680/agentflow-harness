namespace Acme.Core.Money;

/// <summary>An amount of money.</summary>
public readonly struct Amount
{
    public Amount(decimal value)
    {
        Value = value;
    }

    public decimal Value { get; }

    /// <summary>The amount of the given value.</summary>
    public static Amount Of(decimal value)
    {
        return new Amount(value);
    }
}
