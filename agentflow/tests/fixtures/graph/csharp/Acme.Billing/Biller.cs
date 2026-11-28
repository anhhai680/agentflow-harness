using System;
using Acme.Core.Money;
using Clock = Acme.Core.SystemClock;
using static Acme.Core.Checks.Guard;

namespace Acme.Billing.Api;

/// <summary>Bills one customer.</summary>
public partial class Biller
{
    public DateTime LastBilled { get; private set; }

    public Amount Bill(string id, decimal value)
    {
        NotNull(id);
        LastBilled = Clock.Now();
        return Amount.Of(value + Tax.On(value));
    }
}
