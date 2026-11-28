namespace Acme.Core
{
    namespace Checks
    {
        /// <summary>Argument checks.</summary>
        public static class Guard
        {
            public static void NotNull(object value)
            {
                if (value == null)
                {
                    throw new ArgumentException("value");
                }
            }
        }
    }
}
