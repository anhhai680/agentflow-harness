using System;

namespace Acme.Core
{
    /// <summary>The wall clock.</summary>
    public class SystemClock
    {
        public static DateTime Now()
        {
            return DateTime.UtcNow;
        }
    }
}
