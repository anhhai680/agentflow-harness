namespace Acme.Billing
{
    /// <summary>The tax added to every bill.</summary>
    internal static class Tax
    {
        public const decimal Rate = 0.2m;

        public static decimal On(decimal value)
        {
            return value * Rate;
        }
    }
}
